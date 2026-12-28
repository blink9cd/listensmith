import Foundation
import Testing
@testable import SpotifyCore

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

enum StubEdgeError: Error {
  case boom
}

actor FailingEdgeHTTPClient: HTTPClient {
  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    .failed(reason: "connection refused")
  }
}

func makeEdgeSnapshot(
  kind: TrackKind = .track,
  trackId: String = "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
  durationSeconds: Double? = 180.0,
  positionSeconds: Double? = 10.0,
  state: PlayerState = .playing
) -> TrackSnapshot {
  TrackSnapshot(
    kind: kind,
    trackId: trackId,
    title: "Paper Comet",
    artist: "Velvet Marsh",
    album: "Tin Harbor",
    durationSeconds: durationSeconds,
    positionSeconds: positionSeconds,
    state: state
  )
}

@Test func adapterConfigDeviceIdentityMirrorsConfiguredFields() throws {
  let config = try AdapterConfig(device: "Studio Mac", deviceType: "desktop")
  #expect(config.deviceIdentity == DeviceIdentity(device: "Studio Mac", deviceType: "desktop"))
}

@Test func engineCoversIdleAdQuitPausedStartAndPositionlessNotice() {
  var engine = Engine()
  let base = Date(timeIntervalSince1970: 1_735_000_000.0)

  #expect(
    engine.ingest(makeEdgeSnapshot(kind: .advertisement, trackId: "spotify:ad:1"), at: base)
      == EngineOutput()
  )
  #expect(engine.spotifyQuit(at: base) == EngineOutput())

  // Start a play with nil position to cover default initial position and nil lastReadAt.
  let nilPosStart = engine.ingest(
    makeEdgeSnapshot(positionSeconds: nil, state: .playing),
    at: base
  )
  #expect(nilPosStart.nowPlaying?.positionSeconds == 0.0)
  _ = engine.ingest(makeEdgeSnapshot(positionSeconds: nil, state: .stopped), at: base)

  // Start paused, receive paused notice without position, then resume.
  let startedPaused = engine.ingest(
    makeEdgeSnapshot(positionSeconds: 5.0, state: .paused),
    at: base
  )
  #expect(startedPaused.nowPlaying?.state == .paused)
  #expect(
    engine.ingest(
      makeEdgeSnapshot(positionSeconds: nil, state: .paused),
      at: base.addingTimeInterval(2)
    ) == EngineOutput()
  )
  let resumed = engine.ingest(
    makeEdgeSnapshot(positionSeconds: 5.0, state: .playing),
    at: base.addingTimeInterval(4)
  )
  #expect(resumed.nowPlaying?.state == .playing)
}

@Test func engineCoversSparseNoticesSleepRuleAndHeartbeatClamping() {
  var engine = Engine()
  let base = Date(timeIntervalSince1970: 1_735_000_000.0)
  _ = engine.ingest(makeEdgeSnapshot(positionSeconds: 5.0, state: .playing), at: base)

  let sparsePlaying = TrackSnapshot(
    kind: .track,
    trackId: "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    title: "Paper Comet",
    artist: "Velvet Marsh",
    album: nil,
    durationSeconds: nil,
    positionSeconds: nil,
    state: .playing
  )
  #expect(engine.ingest(sparsePlaying, at: base.addingTimeInterval(1)) == EngineOutput())

  var sparsePaused = sparsePlaying
  sparsePaused.state = .paused
  #expect(
    engine.ingest(sparsePaused, at: base.addingTimeInterval(2)).nowPlaying?.state == .paused
  )
  _ = engine.ingest(
    makeEdgeSnapshot(positionSeconds: 7.0, state: .playing),
    at: base.addingTimeInterval(4)
  )

  #expect(engine.heartbeat(at: base.addingTimeInterval(400))?.positionSeconds == 180.0)
  #expect(engine.heartbeat(at: base.addingTimeInterval(2_000)) == nil)

  let stopped = engine.ingest(
    makeEdgeSnapshot(positionSeconds: nil, state: .stopped),
    at: base.addingTimeInterval(2_100)
  )
  #expect(stopped.nowPlaying?.state == .stopped)
  #expect(engine.openPlay == nil)

  _ = engine.ingest(
    makeEdgeSnapshot(durationSeconds: nil, positionSeconds: 10.0, state: .playing),
    at: base.addingTimeInterval(2_200)
  )
  #expect(engine.heartbeat(at: base.addingTimeInterval(2_230))?.positionSeconds == 40.0)
}

@Test func loopbackHTTPClientRefusesNonLoopbackAndHandlesResponses() async {
  let client = LoopbackHTTPClient()
  let nonLoopback = await client.post(
    url: URL(string: "https://example.com/1/submit-listens")!,
    headers: [:],
    body: Data(),
    timeout: 1.0
  )
  #expect(nonLoopback == .failed(reason: "non-loopback host refused"))

  let url = URL(string: "http://127.0.0.1:47831/1/submit-listens")!
  #expect(
    LoopbackHTTPClient.handleDataTaskResponse(
      data: nil, response: nil, error: URLError(.timedOut)
    ) == .failed(reason: "URL error \(URLError.timedOut.rawValue)")
  )
  #expect(
    LoopbackHTTPClient.handleDataTaskResponse(
      data: nil, response: nil, error: StubEdgeError.boom
    ) == .failed(reason: "transport error")
  )
  #expect(
    LoopbackHTTPClient.handleDataTaskResponse(
      data: nil,
      response: URLResponse(
        url: url, mimeType: nil, expectedContentLength: 0, textEncodingName: nil
      ),
      error: nil
    ) == .failed(reason: "not an HTTP response")
  )

  let okResponse = HTTPURLResponse(
    url: url, statusCode: 200, httpVersion: nil, headerFields: nil
  )
  #expect(
    LoopbackHTTPClient.handleDataTaskResponse(data: nil, response: okResponse, error: nil)
      == .response(status: 200, body: Data())
  )
  let huge = Data(repeating: 0x61, count: LoopbackHTTPClient.maxBodyBytes + 32)
  let capped = LoopbackHTTPClient.handleDataTaskResponse(
    data: huge, response: okResponse, error: nil
  )
  #expect(
    capped == .response(status: 200, body: Data(huge.prefix(LoopbackHTTPClient.maxBodyBytes))))
}

@Test @MainActor func nowPlayingSinkHandlesPreparationAndTransportFailures() async {
  let relayURL = URL(string: "http://127.0.0.1:47832/1/submit-listens")!
  let event = NowPlayingEvent(
    snapshot: makeEdgeSnapshot(),
    playId: "12345678-1234-4123-8123-123456789abc",
    state: .playing,
    positionSeconds: 10.0,
    measuredAt: 1_735_000_010.0
  )

  let failingTokenSink = NetworkNowPlayingSink(
    client: FailingEdgeHTTPClient(),
    relayURL: { relayURL },
    token: { throw StubEdgeError.boom },
    version: "0.1.0"
  )
  failingTokenSink.publish(event)
  await failingTokenSink.waitUntilIdle()
  #expect(failingTokenSink.lastError == "relay request preparation failed")

  let transportFailSink = NetworkNowPlayingSink(
    client: FailingEdgeHTTPClient(),
    relayURL: { relayURL },
    token: { "secret" },
    version: "0.1.0"
  )
  transportFailSink.publish(event)
  await transportFailSink.waitUntilIdle()
  #expect(transportFailSink.lastError == "relay unreachable: connection refused")
}

@Test func noticeParserHandlesBoolFloatNSNumberAndInvalidEpisodeMetadata() throws {
  let payload: [AnyHashable: Any] = [
    "Player State": "Playing",
    "Track ID": "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    "Name": "Paper Comet",
    "Artist": "Velvet Marsh",
    "Duration": Float(120_000),
    "Playback Position": NSNumber(value: Int64(15)),
    "Track Number": NSNumber(value: Int32(4)),
    "Disc Number": 0,
  ]
  let snapshot = try NoticeParser.parse(payload).get()
  #expect(snapshot.durationSeconds == 120.0)
  #expect(snapshot.positionSeconds == 15.0)
  #expect(snapshot.trackNumber == 4)
  #expect(snapshot.discNumber == nil)

  let boolPayload: [AnyHashable: Any] = [
    "Player State": "Playing",
    "Track ID": "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    "Name": "Paper Comet",
    "Artist": "Velvet Marsh",
    "Duration": true,
    "Playback Position": false,
    "Track Number": true,
    "Disc Number": false,
  ]
  let boolSnapshot = try NoticeParser.parse(boolPayload).get()
  #expect(boolSnapshot.durationSeconds == nil)
  #expect(boolSnapshot.positionSeconds == nil)
  #expect(boolSnapshot.trackNumber == nil)
  #expect(boolSnapshot.discNumber == nil)

  let emptyEpisode: [AnyHashable: Any] = [
    "Player State": "Playing",
    "Track ID": "spotify:episode:512ojhOuo1ktJprKbVcKyQ",
    "Name": "Episode 1",
    "Artist": "",
    "Album": "",
  ]
  #expect(NoticeParser.parse(emptyEpisode) == .failure(.emptyArtist))
}

@Test func recordBuilderCoversAdInvalidTrackIdAndNonFiniteDoubles() {
  let adSnapshot = makeEdgeSnapshot(kind: .advertisement, trackId: "spotify:ad:promo")
  let adEvent = NowPlayingEvent(
    snapshot: adSnapshot,
    playId: nil,
    state: .playing,
    positionSeconds: .nan,
    measuredAt: .infinity
  )
  #expect(
    RecordBuilder.playingNow(adEvent, version: "0.1.0")["listen_type"] as? String == "playing_now")

  for badId in ["spotify:track:", "not-a-spotify-uri"] {
    let event = NowPlayingEvent(
      snapshot: makeEdgeSnapshot(kind: .track, trackId: badId),
      state: .playing,
      positionSeconds: 0.0,
      measuredAt: 1_735_000_000.0
    )
    _ = RecordBuilder.playingNow(event, version: "0.1.0")
  }
}
