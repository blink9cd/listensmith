import Foundation
import Testing

@testable import SpotifyCore

@Test @MainActor func coordinatorNoticeActivatesSpotifyRunningAndHandlesPollErrors() async throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let fixture = makeCoordinatorFixture(
    paths: paths,
    gateState: .granted,
    scriptReplies: [
      .success(makeScriptReply(position: 0.0)),
      .success(makeScriptReply(position: 5.0)),
      .success(
        makeScriptReply(
          position: 0.0,
          trackId: "spotify:track:secondTrackId12345",
          title: "Next Track"
        )
      ),
      .success("malformed-reply"),
      .failure(AppleScriptReadError.emptyResult),
    ]
  )
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)

  fixture.coordinator.start(spotifyInitiallyRunning: false, at: baseTime)
  // Notice while Spotify was not marked running marks it running and checks Automation.
  fixture.coordinator.handlePlaybackNotice(
    makePlayingNotice(position: 0.0),
    at: baseTime.addingTimeInterval(1.0)
  )
  #expect(fixture.coordinator.spotifyRunning)
  #expect(fixture.gate.calls == [true])

  // Poll ticks advance play, then switch tracks to close the first play and persist status.
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(6.0))
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(8.0))
  #expect(try fixture.statusStore.read().queueDepth == 1)

  // Malformed AppleScript reply and reader failure are logged without crashing.
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(10.0))
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(12.0))
  await fixture.sink.waitUntilIdle()
}

@Test @MainActor func coordinatorRecordsDrainErrorsAndSurvivesStorageFailures() async throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  // 503 from store causes handleDrainTick to record lastError.
  let fixture = makeCoordinatorFixture(
    paths: paths,
    gateState: .granted,
    scriptReplies: [
      .success(makeScriptReply(position: 0.0)),
      .success(makeScriptReply(position: 5.0)),
    ],
    httpStatus: 503
  )
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)
  fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(1.0))
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(6.0))
  fixture.coordinator.handleSpotifyTerminated(at: baseTime.addingTimeInterval(7.0))
  await fixture.coordinator.handleDrainTick(at: baseTime.addingTimeInterval(60.0))
  #expect(fixture.coordinator.lastError == "store unavailable")
  await fixture.sink.waitUntilIdle()
}

@Test @MainActor func coordinatorHandlesUnwritableQueueAndUnreadableStatusDirectories() throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer {
    try? FileManager.default.setAttributes(
      [.posixPermissions: 0o700], ofItemAtPath: paths.queueDir.path)
    try? FileManager.default.setAttributes(
      [.posixPermissions: 0o700], ofItemAtPath: paths.refusedDir.path)
    try? FileManager.default.removeItem(at: root)
  }

  // Plant regular files at queueDir and stateDir so enqueue and status writes fail.
  try FileManager.default.createDirectory(at: paths.dataDir, withIntermediateDirectories: true)
  try Data("file".utf8).write(to: paths.queueDir)
  try Data("file".utf8).write(to: paths.stateDir)

  let fixture = makeCoordinatorFixture(
    paths: paths,
    gateState: .granted,
    scriptReplies: [
      .success(makeScriptReply(position: 0.0)),
      .success(makeScriptReply(position: 5.0)),
    ]
  )
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)
  fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(1.0))
  fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(6.0))
  fixture.coordinator.handleSpotifyTerminated(at: baseTime.addingTimeInterval(7.0))
  #expect(fixture.coordinator.lastError == "queue write failed")

  // Unreadable queueDir and refusedDir trigger the ?? 0 fallbacks in persistStatus.
  try FileManager.default.removeItem(at: paths.queueDir)
  try FileManager.default.createDirectory(at: paths.queueDir, withIntermediateDirectories: true)
  try FileManager.default.createDirectory(at: paths.refusedDir, withIntermediateDirectories: true)
  try FileManager.default.setAttributes(
    [.posixPermissions: 0o000], ofItemAtPath: paths.queueDir.path)
  try FileManager.default.setAttributes(
    [.posixPermissions: 0o000],
    ofItemAtPath: paths.refusedDir.path
  )
  fixture.coordinator.handleSpotifyLaunched(at: baseTime.addingTimeInterval(8.0))
}
