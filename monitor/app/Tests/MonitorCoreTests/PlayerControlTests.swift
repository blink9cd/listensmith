import Foundation
import Testing

@testable import MonitorCore

@Test func encodesAllPlayerCommandsAndDerivesControlURL() {
  #expect(
    String(bytes: PlayerCommand.previous.encodedBody(), encoding: .utf8)
      == #"{"action":"previous"}"#)
  #expect(
    String(bytes: PlayerCommand.playPause.encodedBody(), encoding: .utf8)
      == #"{"action":"playpause"}"#)
  #expect(
    String(bytes: PlayerCommand.next.encodedBody(), encoding: .utf8)
      == #"{"action":"next"}"#)
  #expect(
    String(bytes: PlayerCommand.seek(12.5).encodedBody(), encoding: .utf8)
      == #"{"action":"seek","position_seconds":12.500}"#)
  #expect(
    String(bytes: PlayerCommand.seek(-3).encodedBody(), encoding: .utf8)
      == #"{"action":"seek","position_seconds":0.000}"#)
  #expect(
    String(bytes: PlayerCommand.seek(.nan).encodedBody(), encoding: .utf8)
      == #"{"action":"seek","position_seconds":0.000}"#)
  #expect(
    String(bytes: PlayerCommand.seek(.infinity).encodedBody(), encoding: .utf8)
      == #"{"action":"seek","position_seconds":0.000}"#)
  #expect(
    String(bytes: PlayerCommand.seek(-.infinity).encodedBody(), encoding: .utf8)
      == #"{"action":"seek","position_seconds":0.000}"#)

  #expect(
    Sample.settings.playerControlURL?.absoluteString
      == "http://127.0.0.1:47832/1/player-control")
  let noPort = MonitorSettings(
    format: 1, python: "/p", listensmith: "/l", scrobbler: nil,
    relayURL: URL(string: "http://localhost/")!)
  #expect(noPort.playerControlURL == nil)
}

@MainActor
@Test func playerControllerPostsWithTokenHandlesFailureAndStops() {
  let poster = FakePoster()
  let tokens = FakeTokenReader()
  tokens.answer = .token("abc123")
  let player = PlayerController(settings: Sample.settings, poster: poster, tokens: tokens)

  var results: [Bool] = []
  player.send(.playPause) { results.append($0) }
  #expect(poster.requests.count == 1)
  #expect(poster.requests[0].request.headers["Authorization"] == "Token abc123")
  // M1: Monitor's 6.0 s timeout stays strictly above relay's 5.5 s RUNNER_WAIT_TIMEOUT_S.
  #expect(PlayerController.timeoutSeconds == 6)
  #expect(poster.requests[0].request.timeoutSeconds > 5.5)
  poster.answer(.fetched(Data(#"{"status":"ok"}"#.utf8)))
  #expect(results == [true])

  player.send(.next) { results.append($0) }
  poster.answer(.failed("down"))
  #expect(results == [true, false])

  player.send(.previous)
  player.stop()
  #expect(poster.requests.last?.handle.canceled == true)

  // Missing token refuses without posting.
  let missingTokens = FakeTokenReader()
  missingTokens.answer = .refused("no")
  let noToken = PlayerController(settings: Sample.settings, poster: poster, tokens: missingTokens)
  var failed: Bool?
  noToken.send(.playPause) { failed = $0 }
  #expect(failed == false)
}

@MainActor
@Test func monitorControllerForwardsPlayerCommands() {
  let unconfigured = MonitorController(
    settings: .failed(.missing), runner: FakeRunner(), source: FakeEventSource(),
    clock: FakeClock(), fetcher: FakeFetcher(), poster: FakePoster(),
    tokens: FakeTokenReader(), preferences: FakePreferenceStore(),
    acknowledgmentStore: FakeAcknowledgmentStore(), hostName: Sample.hostName)
  #expect(unconfigured.pendingPlaying == nil)
  unconfigured.sendPlayerCommand(.playPause)

  let poster = FakePoster()
  let source = FakeEventSource()
  let controller = MonitorController(
    settings: .loaded(Sample.settings), runner: FakeRunner(), source: source,
    clock: FakeClock(), fetcher: FakeFetcher(), poster: poster,
    tokens: FakeTokenReader(), preferences: FakePreferenceStore(),
    acknowledgmentStore: FakeAcknowledgmentStore(), hostName: Sample.hostName)
  controller.start()
  controller.sendPlayerCommand(.next)
  #expect(controller.pendingPlaying == nil)
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == true)
  #expect(poster.requests.count == 2)
  #expect(poster.requests[1].request.url.path == "/1/player-control")
  // Failed play/pause reverts pendingPlaying back to nil.
  poster.answer(.failed("err"))
  #expect(controller.pendingPlaying == nil)
  // Authoritative HTTP readback holds pendingPlaying across mismatched heartbeats until SSE matches.
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == true)
  poster.answer(.fetched(Data(#"{"status":"ok","state":"playing"}"#.utf8)))
  #expect(controller.pendingPlaying == true)
  source.send(Sample.frame(state: "paused"))
  #expect(controller.pendingPlaying == true)
  source.send(Sample.frame(state: "playing"))
  #expect(controller.pendingPlaying == nil)
  // Authoritative "paused" readback updates pendingPlaying even if Music flipped externally.
  controller.sendPlayerCommand(.playPause)
  poster.answer(.fetched(Data(#"{"status":"ok","state":"paused"}"#.utf8)))
  #expect(controller.pendingPlaying == false)
  source.send(Sample.frame(state: "paused"))
  #expect(controller.pendingPlaying == nil)
  // HTTP 200 without state clears pendingPlaying immediately so it never sticks.
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == true)
  // Rapid second click supersedes the first; answering the first is ignored by gen guard.
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == false)
  poster.answer(
    .fetched(Data(#"{"status":"ok","state":"playing"}"#.utf8)), at: poster.requests.count - 2)
  #expect(controller.pendingPlaying == false)
  poster.answer(.fetched(Data("{}".utf8)))
  #expect(controller.pendingPlaying == nil)
  // Disconnecting (no latest view) also clears pendingPlaying.
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == true)
  source.end("dropped")
  #expect(controller.pendingPlaying == nil)
  controller.stop()
}

@MainActor
@Test func pendingPlayingHandlesSSERacesAndStopCleanly() {
  let poster = FakePoster()
  let source = FakeEventSource()
  let clock = FakeClock()
  let controller = MonitorController(
    settings: .loaded(Sample.settings), runner: FakeRunner(), source: source,
    clock: clock, fetcher: FakeFetcher(), poster: poster,
    tokens: FakeTokenReader(), preferences: FakePreferenceStore(),
    acknowledgmentStore: FakeAcknowledgmentStore(), hostName: Sample.hostName)
  controller.start()

  // Race 1: SSE updates to "playing" before the HTTP POST finishes; late HTTP reply must not
  // re-arm pendingPlaying and leave it stuck.
  source.send(Sample.frame(state: "paused"))
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == true)
  source.send(Sample.frame(state: "playing"))
  #expect(controller.pendingPlaying == nil)
  poster.answer(.fetched(Data(#"{"status":"ok","state":"playing"}"#.utf8)))
  #expect(controller.pendingPlaying == nil)

  // Race 2: While POST is in flight, SSE moves playing -> paused (external flip); stale HTTP
  // reply reporting "playing" must not overwrite the newer paused SSE state.
  source.send(Sample.frame(state: "paused"))
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == true)
  source.send(Sample.frame(state: "playing"))
  source.send(Sample.frame(state: "paused"))
  #expect(controller.pendingPlaying == nil)
  poster.answer(.fetched(Data(#"{"status":"ok","state":"playing"}"#.utf8)))
  #expect(controller.pendingPlaying == nil)

  // Race 3: Stream disconnects while POST is in flight; late HTTP reply must not re-arm.
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == true)
  source.end("dropped")
  #expect(controller.pendingPlaying == nil)
  poster.answer(.fetched(Data(#"{"status":"ok","state":"playing"}"#.utf8)))
  #expect(controller.pendingPlaying == nil)

  // Race 3b: Disconnect reconcile while already disconnected (lastLivePlaying == nil) still
  // invalidates an in-flight togglePlayPause reply.
  clock.advance(by: 2)
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == true)
  source.end("dropped-again")
  #expect(controller.pendingPlaying == nil)
  poster.answer(.fetched(Data(#"{"status":"ok","state":"playing"}"#.utf8)))
  #expect(controller.pendingPlaying == nil)

  // Race 4: HTTP reply already matches current live SSE state; clear pendingPlaying immediately.
  clock.advance(by: 5)
  source.send(Sample.frame(state: "paused"))
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == true)
  poster.answer(.fetched(Data(#"{"status":"ok","state":"paused"}"#.utf8)))
  #expect(controller.pendingPlaying == nil)

  // Race 5: stop() invalidates any in-flight play/pause callback even if it fires late.
  controller.sendPlayerCommand(.playPause)
  #expect(controller.pendingPlaying == true)
  controller.stop()
  #expect(controller.pendingPlaying == nil)
  poster.answer(.fetched(Data(#"{"status":"ok","state":"playing"}"#.utf8)))
  #expect(controller.pendingPlaying == nil)
}

@Test func seekPositionClampsValidInputsAndRejectsInvalidOnes() {
  #expect(PlayerControl.seekPosition(fraction: 0, duration: 200) == 0)
  #expect(PlayerControl.seekPosition(fraction: 0.25, duration: 200) == 50)
  #expect(PlayerControl.seekPosition(fraction: 1, duration: 200) == 200)
  #expect(PlayerControl.seekPosition(fraction: -0.5, duration: 200) == 0)
  #expect(PlayerControl.seekPosition(fraction: 1.5, duration: 200) == 200)

  #expect(PlayerControl.seekPosition(fraction: 0.5, duration: 0) == nil)
  #expect(PlayerControl.seekPosition(fraction: 0.5, duration: -10) == nil)
  #expect(PlayerControl.seekPosition(fraction: 0.5, duration: .nan) == nil)
  #expect(PlayerControl.seekPosition(fraction: 0.5, duration: .infinity) == nil)
  #expect(PlayerControl.seekPosition(fraction: 0.5, duration: -.infinity) == nil)
  #expect(PlayerControl.seekPosition(fraction: .nan, duration: 200) == nil)
  #expect(PlayerControl.seekPosition(fraction: .infinity, duration: 200) == nil)
  #expect(PlayerControl.seekPosition(fraction: -.infinity, duration: 200) == nil)
}

@Test func trackLineCarriesDurationSecondsForSeeking() {
  let track = RelayTrack(title: "Song", durationSeconds: 245)
  let view = RelayView(state: .playing, positionSeconds: 60, track: track)
  let feed = FeedState(status: .connected, latest: ArrivedView(view: view, arrivedAt: 10))
  let model = MenuModel.build(
    settings: Sample.settings, board: HealthBoard(), feed: feed, now: 10,
    hostName: Sample.hostName)
  guard case .ready(let ready) = model.content, case .track(let line) = ready.nowPlaying else {
    Issue.record("Expected track line")
    return
  }
  #expect(line.durationSeconds == 245)
}
