import Foundation
import Testing

@testable import SpotifyCore

@Test @MainActor func coordinatorDoesNotCallAppleScriptWhenSpotifyNotRunning() throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let fixture = makeCoordinatorFixture(
    paths: paths,
    gateState: .granted,
    scriptReplies: [.success(makeScriptReply())]
  )
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)

  fixture.coordinator.start(spotifyInitiallyRunning: false, at: baseTime)
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(2.0))

  #expect(fixture.gate.calls.isEmpty)
  #expect(fixture.reader.callCount == 0)

  let status = try fixture.statusStore.read()
  #expect(status.running)
  #expect(!status.spotifyRunning)
  #expect(status.automationState == .unknown)

  fixture.coordinator.stop(at: baseTime.addingTimeInterval(4.0))
  let stoppedStatus = try fixture.statusStore.read()
  #expect(!stoppedStatus.running)
  #expect(!fixture.coordinator.running)
}

@Test @MainActor func coordinatorPromptsAutomationOnceOnFirstRunningDetection() async throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let fixture = makeCoordinatorFixture(
    paths: paths,
    gateState: .granted,
    scriptReplies: [.success(makeScriptReply(position: 5.0))]
  )
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)

  fixture.coordinator.start(spotifyInitiallyRunning: false, at: baseTime)
  #expect(fixture.gate.calls.isEmpty)

  fixture.coordinator.handleSpotifyLaunched(at: baseTime.addingTimeInterval(1.0))
  #expect(fixture.gate.calls == [true])

  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(3.0))
  await fixture.sink.waitUntilIdle()

  #expect(fixture.reader.callCount == 1)
  let relayRequests = await fixture.client.requests.filter { $0.url.port == 47832 }
  #expect(relayRequests.count == 1)
  let info = try extractAdditionalInfo(from: relayRequests[0].body)
  #expect(
    info["ls_artwork_url"] as? String == "https://i.scdn.co/image/ab67616d0000b2731234567890abcdef"
  )

  fixture.coordinator.handleSpotifyTerminated(at: baseTime.addingTimeInterval(4.0))
  fixture.coordinator.handleSpotifyLaunched(at: baseTime.addingTimeInterval(5.0))
  #expect(fixture.gate.calls == [true])
}

@Test @MainActor func coordinatorDegradesWhenDeniedAndPromotesOnDrainTick() async throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let fixture = makeCoordinatorFixture(
    paths: paths,
    gateState: .denied,
    scriptReplies: [.success(makeScriptReply(position: 15.0))]
  )
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)

  fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  #expect(fixture.gate.calls == [true])
  #expect(try fixture.statusStore.read().automationState == .denied)

  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(2.0))
  #expect(fixture.reader.callCount == 0)

  fixture.coordinator.handlePlaybackNotice(
    makePlayingNotice(position: 10.0),
    at: baseTime.addingTimeInterval(4.0)
  )
  await fixture.sink.waitUntilIdle()
  #expect(fixture.reader.callCount == 0)

  let noticeRelayRequests = await fixture.client.requests.filter { $0.url.port == 47832 }
  #expect(noticeRelayRequests.count == 1)
  #expect(try extractAdditionalInfo(from: noticeRelayRequests[0].body)["ls_artwork_url"] == nil)

  fixture.gate.setState(.granted)
  await fixture.coordinator.handleDrainTick(at: baseTime.addingTimeInterval(60.0))
  #expect(fixture.gate.calls == [true, false])
  #expect(try fixture.statusStore.read().automationState == .granted)

  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(62.0))
  #expect(fixture.reader.callCount == 1)
}

@Test @MainActor func coordinatorPromotesFromDeniedToGrantedOnSpotifyRelaunch() throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let fixture = makeCoordinatorFixture(paths: paths, gateState: .denied)
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)

  fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  #expect(fixture.gate.calls == [true])
  #expect(try fixture.statusStore.read().automationState == .denied)

  fixture.coordinator.handleSpotifyTerminated(at: baseTime.addingTimeInterval(5.0))
  fixture.gate.setState(.granted)
  fixture.coordinator.handleSpotifyLaunched(at: baseTime.addingTimeInterval(10.0))

  #expect(fixture.gate.calls == [true, false])
  #expect(try fixture.statusStore.read().automationState == .granted)
}

@Test @MainActor func coordinatorIncrementsDroppedNoticesInStatusJson() throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let fixture = makeCoordinatorFixture(paths: paths, gateState: .granted)
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)

  fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  fixture.coordinator.handlePlaybackNotice([:], at: baseTime.addingTimeInterval(1.0))
  fixture.coordinator.handlePlaybackNotice(
    ["Player State": "Bogus"],
    at: baseTime.addingTimeInterval(2.0)
  )

  #expect(fixture.coordinator.droppedNotices == 2)
  let status = try fixture.statusStore.read()
  #expect(status.droppedNotices == 2)
}

@Test @MainActor func coordinatorHandlesSpotifyTerminationAndDrainsClosedPlay() async throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let fixture = makeCoordinatorFixture(
    paths: paths,
    gateState: .granted,
    scriptReplies: [
      .success(makeScriptReply(position: 0.0)),
      .success(makeScriptReply(position: 5.0)),
      .success(makeScriptReply(position: 7.0)),
    ]
  )
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)

  fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(1.0))
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(6.0))
  await fixture.sink.waitUntilIdle()

  fixture.coordinator.handleSpotifyTerminated(at: baseTime.addingTimeInterval(7.0))
  await fixture.sink.waitUntilIdle()

  let callsAtTerminate = fixture.reader.callCount
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(9.0))
  #expect(fixture.reader.callCount == callsAtTerminate)

  let relayRequests = await fixture.client.requests.filter { $0.url.port == 47832 }
  let lastRelay = try #require(relayRequests.last)
  #expect(try extractAdditionalInfo(from: lastRelay.body)["ls_state"] as? String == "stopped")

  let statusBeforeDrain = try fixture.statusStore.read()
  #expect(!statusBeforeDrain.spotifyRunning)
  #expect(statusBeforeDrain.queueDepth == 1)

  await fixture.coordinator.handleDrainTick(at: baseTime.addingTimeInterval(60.0))
  let storeRequests = await fixture.client.requests.filter { $0.url.port == 47831 }
  #expect(storeRequests.count == 1)

  let statusAfterDrain = try fixture.statusStore.read()
  #expect(statusAfterDrain.queueDepth == 0)
  #expect(statusAfterDrain.lastStoreOkAt != nil)
}

@Test @MainActor func coordinatorNoticeTriggersAppleScriptWhenGrantedAndFallsBackOnError()
  async throws
{
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let fixture = makeCoordinatorFixture(
    paths: paths,
    gateState: .granted,
    scriptReplies: [
      .success(makeScriptReply(position: 12.0)),
      .failure(AppleScriptReadError.scriptFailed(code: -1743)),
    ]
  )
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)

  fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  fixture.coordinator.handlePlaybackNotice(
    makePlayingNotice(position: 12.0),
    at: baseTime.addingTimeInterval(1.0)
  )
  await fixture.sink.waitUntilIdle()
  #expect(fixture.reader.callCount == 1)

  fixture.coordinator.handlePlaybackNotice(
    makePlayingNotice(
      position: 0.0,
      trackId: "spotify:track:secondTrackId12345",
      title: "Fallback Track"
    ),
    at: baseTime.addingTimeInterval(2.0)
  )
  await fixture.sink.waitUntilIdle()
  #expect(fixture.reader.callCount == 2)

  let relayRequests = await fixture.client.requests.filter { $0.url.port == 47832 }
  #expect(relayRequests.count == 2)
  #expect(
    try extractTrackMetadata(from: relayRequests[1].body)["track_name"] as? String
      == "Fallback Track")
}

@Test @MainActor func coordinatorEmitsHeartbeatInNoticeOnlyModeWithoutAppleScript() async throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let fixture = makeCoordinatorFixture(paths: paths, gateState: .denied)
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)

  fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  fixture.coordinator.handlePlaybackNotice(makePlayingNotice(position: 5.0), at: baseTime)
  await fixture.sink.waitUntilIdle()
  #expect(await fixture.client.requests.count == 1)

  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(10.0))
  await fixture.sink.waitUntilIdle()
  #expect(await fixture.client.requests.count == 1)
  #expect(fixture.reader.callCount == 0)

  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(30.0))
  await fixture.sink.waitUntilIdle()
  #expect(await fixture.client.requests.count == 2)
  #expect(fixture.reader.callCount == 0)
}
