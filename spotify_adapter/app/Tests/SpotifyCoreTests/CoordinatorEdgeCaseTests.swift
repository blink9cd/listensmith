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

  await fixture.coordinator.start(spotifyInitiallyRunning: false, at: baseTime)
  // Notice while Spotify was not marked running marks it running and checks Automation.
  await fixture.coordinator.handlePlaybackNotice(
    makePlayingNotice(position: 0.0),
    at: baseTime.addingTimeInterval(1.0)
  )
  #expect(fixture.coordinator.spotifyRunning)
  #expect(fixture.gate.calls == [true])

  // Poll ticks advance play, then switch tracks to close the first play and persist status.
  await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(6.0))
  await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(8.0))
  #expect(try fixture.statusStore.read().queueDepth == 1)

  // Malformed AppleScript reply and reader failure are logged without crashing.
  await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(10.0))
  await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(12.0))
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
  await fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(1.0))
  await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(6.0))
  fixture.coordinator.handleSpotifyTerminated(at: baseTime.addingTimeInterval(7.0))
  await fixture.coordinator.handleDrainTick(at: baseTime.addingTimeInterval(60.0))
  #expect(fixture.coordinator.lastError == "store unavailable")
  await fixture.sink.waitUntilIdle()
}

@Test @MainActor func coordinatorHandlesUnwritableQueueAndClearsLastErrorWhenResolved()
  async throws
{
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
      .success(makeScriptReply(position: 0.0)),
      .success(makeScriptReply(position: 5.0)),
    ]
  )
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)
  await fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(1.0))
  await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(6.0))
  fixture.coordinator.handleSpotifyTerminated(at: baseTime.addingTimeInterval(7.0))
  #expect(fixture.coordinator.lastError == "queue write failed")

  // Restore queueDir and stateDir, then close another play to verify lastError clears.
  try FileManager.default.removeItem(at: paths.queueDir)
  try FileManager.default.removeItem(at: paths.stateDir)
  try FileManager.default.createDirectory(
    at: paths.queueDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
  try FileManager.default.createDirectory(
    at: paths.stateDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
  await fixture.coordinator.handleSpotifyLaunched(at: baseTime.addingTimeInterval(8.0))
  await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(9.0))
  await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(14.0))
  fixture.coordinator.handleSpotifyTerminated(at: baseTime.addingTimeInterval(15.0))
  #expect(fixture.coordinator.lastError == nil)

  // Unreadable queueDir and refusedDir trigger the ?? 0 fallbacks in persistStatus.
  try FileManager.default.createDirectory(at: paths.refusedDir, withIntermediateDirectories: true)
  try FileManager.default.setAttributes(
    [.posixPermissions: 0o000], ofItemAtPath: paths.queueDir.path)
  try FileManager.default.setAttributes(
    [.posixPermissions: 0o000],
    ofItemAtPath: paths.refusedDir.path
  )
  await fixture.coordinator.handleSpotifyLaunched(at: baseTime.addingTimeInterval(16.0))
}

@Test @MainActor func coordinatorTransitionsToDeniedOnAutomationRevocationCodes() async throws {
  for code in [-1743, -1744] {
    let (root, paths) = try makeCoordinatorTempLayout()
    defer { try? FileManager.default.removeItem(at: root) }

    let fixture = makeCoordinatorFixture(
      paths: paths,
      gateState: .granted,
      scriptReplies: [.failure(AppleScriptReadError.scriptFailed(code: code))]
    )
    let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)
    await fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
    #expect(fixture.coordinator.automationState == .granted)

    await fixture.coordinator.handlePollTick(at: baseTime.addingTimeInterval(2.0))
    #expect(fixture.coordinator.automationState == .denied)
    #expect(try fixture.statusStore.read().automationState == .denied)
  }
}

@Test @MainActor func coordinatorFallsBackToNoticeWhenAppleScriptReplyIsMalformed() async throws {
  let (root, paths) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let fixture = makeCoordinatorFixture(
    paths: paths,
    gateState: .granted,
    scriptReplies: [.success("malformed-reply")]
  )
  let baseTime = Date(timeIntervalSince1970: 1_735_000_000.0)
  await fixture.coordinator.start(spotifyInitiallyRunning: true, at: baseTime)
  await fixture.coordinator.handlePlaybackNotice(
    makePlayingNotice(title: "Notice Fallback Track"),
    at: baseTime.addingTimeInterval(1.0)
  )
  await fixture.sink.waitUntilIdle()
  #expect(fixture.coordinator.automationState == .granted)
  #expect(fixture.reader.callCount == 1)
  let requests = await fixture.client.requests
  #expect(requests.count == 1)
  let meta = try extractTrackMetadata(from: try #require(requests.first?.body))
  #expect(meta["track_name"] as? String == "Notice Fallback Track")
}

@Test func atomicWriteEnsureDirectoryRejectsInvalidPathFileParentAndReadOnlyParent() throws {
  let (root, _) = try makeCoordinatorTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  // Target outside owning root -> EINVAL.
  #expect(throws: NSError(domain: NSPOSIXErrorDomain, code: Int(EINVAL))) {
    try AtomicWrite.ensureDirectory(
      root.appendingPathComponent("a"),
      owning: root.appendingPathComponent("b")
    )
  }

  // Regular file as base parent -> open(O_DIRECTORY) fails ENOTDIR.
  let fileParent = root.appendingPathComponent("file-parent")
  try Data("x".utf8).write(to: fileParent)
  #expect(throws: NSError(domain: NSPOSIXErrorDomain, code: Int(ENOTDIR))) {
    try AtomicWrite.ensureDirectory(
      fileParent.appendingPathComponent("child"),
      owning: fileParent.appendingPathComponent("child")
    )
  }

  // Read-only parent directory (0o500) -> mkdirat fails EACCES.
  let readOnlyParent = root.appendingPathComponent("ro-parent")
  try FileManager.default.createDirectory(
    at: readOnlyParent, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o500])
  defer {
    try? FileManager.default.setAttributes(
      [.posixPermissions: 0o700], ofItemAtPath: readOnlyParent.path)
  }
  #expect(throws: NSError(domain: NSPOSIXErrorDomain, code: Int(EACCES))) {
    try AtomicWrite.ensureDirectory(
      readOnlyParent.appendingPathComponent("child"),
      owning: readOnlyParent.appendingPathComponent("child")
    )
  }
}
