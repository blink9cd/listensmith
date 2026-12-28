import Foundation
import MenubarKitCore
import Testing

@testable import MonitorCore

private func makeSettings() -> MonitorSettings {
  MonitorSettings(
    format: 1,
    python: "/usr/bin/python3",
    listensmith: "/repo/listensmith.py",
    scrobbler: nil,
    relayURL: URL(string: "http://127.0.0.1:47832/")!)
}

private func snapshotJSON(
  running: Bool = true,
  automationState: String = "granted",
  spotifyRunning: Bool = true,
  queueDepth: Int = 0,
  refusedCount: Int = 0,
  droppedNotices: Int = 0,
  lastError: String? = nil
) throws -> Data {
  var dict: [String: Any] = [
    "running": running,
    "automation_state": automationState,
    "spotify_running": spotifyRunning,
    "queue_depth": queueDepth,
    "refused_count": refusedCount,
    "dropped_notices": droppedNotices,
  ]
  if let lastError {
    dict["last_error"] = lastError
  }
  return try JSONSerialization.data(withJSONObject: dict)
}

@Test func spotifyStatusAdapterDecodesHealthyAndProblems() throws {
  let healthy = try #require(
    SpotifyStatusAdapter.decode(try snapshotJSON(), exitCode: 0))
  #expect(healthy.tool == "spotify")
  #expect(healthy.exitCode == 0)
  #expect(healthy.summary == "healthy")
  #expect(healthy.reasons.isEmpty)

  let degraded = try #require(
    SpotifyStatusAdapter.decode(
      try snapshotJSON(
        running: false,
        automationState: "denied",
        spotifyRunning: false,
        queueDepth: 2,
        refusedCount: 3,
        droppedNotices: 4,
        lastError: "store refused 5m ago"),
      exitCode: 1))
  #expect(degraded.exitCode == 1)
  #expect(
    degraded.reasons.map(\.cause) == [
      "not running",
      "automation permission denied",
      "refused plays",
      "dropped playback notices",
      "last error: store refused",
    ])

  let droppedOnly = try #require(
    SpotifyStatusAdapter.decode(try snapshotJSON(droppedNotices: 2), exitCode: 0))
  #expect(droppedOnly.exitCode == 1)
  #expect(droppedOnly.reasons.map(\.cause) == ["dropped playback notices"])

  let unknownFail = try #require(
    SpotifyStatusAdapter.decode(try snapshotJSON(lastError: "   "), exitCode: 1))
  #expect(unknownFail.exitCode == 1)
  #expect(unknownFail.reasons.map(\.cause) == ["unhealthy"])
}

@Test func spotifyStatusAdapterDecodesMissingUnreadableAndRejectsBadPayloads() throws {
  let missingData = Data(
    #"{"status_file_present":false,"error":"status file not found"}"#.utf8)
  let missing = try #require(SpotifyStatusAdapter.decode(missingData, exitCode: 2))
  #expect(missing.exitCode == 2)
  #expect(missing.reasons.map(\.cause) == ["status file not found"])

  let corruptData = Data(#"{"status_file_present":true,"error":"corrupt"}"#.utf8)
  let corrupt = try #require(SpotifyStatusAdapter.decode(corruptData, exitCode: 1))
  #expect(corrupt.exitCode == 1)
  #expect(corrupt.reasons.map(\.cause) == ["status file unreadable"])

  #expect(SpotifyStatusAdapter.decode(missingData, exitCode: 1) == nil)
  #expect(SpotifyStatusAdapter.decode(try snapshotJSON(), exitCode: 2) == nil)
  #expect(SpotifyStatusAdapter.decode(Data("not json".utf8), exitCode: 1) == nil)
}

@Test func healthJudgeHandlesSpotifySnapshotAndAcknowledgment() throws {
  let row = HealthJudge.answer(
    for: .spotify,
    outcome: .exited(
      code: 1,
      output: try snapshotJSON(automationState: "denied", refusedCount: 1),
      errorTail: ""))
  #expect(row?.light == .attention)
  #expect(
    row?.problems.map(\.id) == [
      "spotify: automation permission denied",
      "spotify: refused plays",
    ])
  #expect(Tool.spotify.displayName == "Spotify")

  let missingRow = HealthJudge.answer(
    for: .spotify,
    outcome: .exited(
      code: 2,
      output: Data(#"{"status_file_present":false,"error":"status file not found"}"#.utf8),
      errorTail: ""))
  #expect(missingRow?.light == .unknown)
}

@Test @MainActor func healthMonitorTracksOptionalSpotifyInstallAndUninstall() throws {
  @MainActor final class Flag {
    var value = false
  }
  let settings = makeSettings()
  let runner = FakeRunner()
  let clock = FakeClock()
  let installed = Flag()

  let monitor = HealthMonitor(
    settings: settings, runner: runner, clock: clock, spotifyInstalled: { installed.value })
  #expect(monitor.board.rows.map(\.tool) == [.relay, .store, .linernotes])

  installed.value = true
  monitor.refresh()
  #expect(monitor.board.rows.map(\.tool) == [.spotify, .relay, .store, .linernotes])
  #expect(runner.isWaiting(for: "spotify"))

  // Uninstalling while a spotify status call is still in flight drops the stale answer.
  installed.value = false
  monitor.refresh()
  #expect(monitor.board.rows.map(\.tool) == [.relay, .store, .linernotes])
  runner.answer(
    containing: "spotify",
    with: .exited(code: 0, output: try snapshotJSON(), errorTail: ""))
  #expect(monitor.board.rows.map(\.tool) == [.relay, .store, .linernotes])
}

@Test func serviceCommandsBuildSpotifyInstallAndUninstall() throws {
  let settings = makeSettings()
  #expect(ServiceRole.spotify.displayName == "Spotify")

  let defaultInstall = try ServiceCommands.spotifyInstall(
    settings: settings, draft: SpotifyServiceDraft()
  ).get()
  #expect(defaultInstall.arguments == ["/repo/listensmith.py", "spotify", "install"])
  #expect(defaultInstall.timeoutSeconds == ServiceCommands.monitorInstallTimeoutSeconds)

  let customInstall = try ServiceCommands.spotifyInstall(
    settings: settings, draft: SpotifyServiceDraft(storePortText: "48001", relayPortText: "48002")
  ).get()
  #expect(
    customInstall.arguments == [
      "/repo/listensmith.py", "spotify", "install", "--store-port=48001", "--relay-port=48002",
    ])

  #expect(
    ServiceCommands.spotifyInstall(
      settings: settings, draft: SpotifyServiceDraft(storePortText: "0"))
      == .failure(.invalidPort))
  #expect(
    ServiceCommands.spotifyInstall(
      settings: settings, draft: SpotifyServiceDraft(relayPortText: "70000"))
      == .failure(.invalidPort))
  #expect(
    ServiceCommands.spotifyInstall(
      settings: settings, draft: SpotifyServiceDraft(storePortText: "bad\0"))
      == .failure(.nulByte))

  let uninstall = ServiceCommands.spotifyUninstall(settings: settings)
  #expect(uninstall.arguments == ["/repo/listensmith.py", "spotify", "uninstall"])
}
