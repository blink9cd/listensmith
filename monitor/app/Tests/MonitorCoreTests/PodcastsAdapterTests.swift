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
  accessState: String = "ok",
  dbFound: Bool = true,
  queueDepth: Int = 0,
  refusedCount: Int = 0,
  skippedRows: Int = 0,
  lastError: String? = nil
) throws -> Data {
  var dict: [String: Any] = [
    "status_file_present": true,
    "running": running,
    "access_state": accessState,
    "db_found": dbFound,
    "queue_depth": queueDepth,
    "refused_count": refusedCount,
    "skipped_rows": skippedRows,
  ]
  if let lastError {
    dict["last_error"] = lastError
  }
  return try JSONSerialization.data(withJSONObject: dict)
}

@Test func podcastsStatusAdapterDecodesHealthyAndProblems() throws {
  let healthy = try #require(
    PodcastsStatusAdapter.decode(try snapshotJSON(), exitCode: 0))
  #expect(healthy.tool == "podcasts")
  #expect(healthy.exitCode == 0)
  #expect(healthy.summary == "healthy")
  #expect(healthy.reasons.isEmpty)

  let fdaDenied = try #require(
    PodcastsStatusAdapter.decode(
      try snapshotJSON(
        running: false,
        accessState: "denied",
        dbFound: false,
        queueDepth: 2,
        refusedCount: 3,
        skippedRows: 1,
        lastError: "store refused 5m ago"),
      exitCode: 1))
  #expect(fdaDenied.exitCode == 1)
  #expect(
    fdaDenied.reasons.map(\.cause) == [
      "not running",
      "Podcasts Full Disk Access is denied",
      "refused plays",
      "last error: store refused",
    ])

  let missingDB = try #require(
    PodcastsStatusAdapter.decode(
      try snapshotJSON(accessState: "missing", dbFound: false), exitCode: 1))
  #expect(missingDB.exitCode == 1)
  #expect(missingDB.reasons.map(\.cause) == ["Apple Podcasts database not found"])

  let unknownFail = try #require(
    PodcastsStatusAdapter.decode(try snapshotJSON(lastError: "   "), exitCode: 1))
  #expect(unknownFail.exitCode == 1)
  #expect(unknownFail.reasons.map(\.cause) == ["unhealthy"])
}

@Test func podcastsStatusAdapterDecodesMissingUnreadableAndRejectsBadPayloads() throws {
  let missingData = Data(
    #"{"status_file_present":false,"error":"status file not found"}"#.utf8)
  let missing = try #require(PodcastsStatusAdapter.decode(missingData, exitCode: 2))
  #expect(missing.exitCode == 2)
  #expect(missing.reasons.map(\.cause) == ["status file not found"])

  let corruptData = Data(#"{"status_file_present":true,"error":"corrupt"}"#.utf8)
  let corrupt = try #require(PodcastsStatusAdapter.decode(corruptData, exitCode: 1))
  #expect(corrupt.exitCode == 1)
  #expect(corrupt.reasons.map(\.cause) == ["status file unreadable"])

  #expect(PodcastsStatusAdapter.decode(missingData, exitCode: 1) == nil)
  #expect(PodcastsStatusAdapter.decode(try snapshotJSON(), exitCode: 2) == nil)
  #expect(PodcastsStatusAdapter.decode(Data("not json".utf8), exitCode: 1) == nil)
}

@Test func healthJudgeHandlesPodcastsFDARemediationAndAcknowledgment() throws {
  let row = try #require(
    HealthJudge.answer(
      for: .podcasts,
      outcome: .exited(
        code: 1,
        output: try snapshotJSON(accessState: "denied", dbFound: false),
        errorTail: "")))
  #expect(row.light == .attention)
  #expect(row.problems.map(\.id) == ["podcasts: Podcasts Full Disk Access is denied"])
  #expect(Tool.podcasts.displayName == "Podcasts")

  let section = StatusSection(row: row)
  #expect(section.remediation == .podcastsFullDiskAccess)

  var board = HealthBoard(tools: [.podcasts])
  board.record(row)
  var acks = Acknowledgments()
  #expect(board.needsAttention(acks))

  acks.acknowledge(row.problems)
  #expect(!board.needsAttention(acks))

  // A different cause breaks the silence.
  let refusedRow = try #require(
    HealthJudge.answer(
      for: .podcasts,
      outcome: .exited(
        code: 1,
        output: try snapshotJSON(refusedCount: 2),
        errorTail: "")))
  #expect(StatusSection(row: refusedRow).remediation == nil)
  board.record(refusedRow)
  #expect(board.needsAttention(acks))

  // Undo restores the FDA-denied problem to attention.
  board.record(row)
  #expect(!board.needsAttention(acks))
  for problem in row.problems { acks.undo(problem.id) }
  #expect(board.needsAttention(acks))

  let missingRow = HealthJudge.answer(
    for: .podcasts,
    outcome: .exited(
      code: 2,
      output: Data(#"{"status_file_present":false,"error":"status file not found"}"#.utf8),
      errorTail: ""))
  #expect(missingRow?.light == .unknown)
}

@Test @MainActor func healthMonitorTracksOptionalPodcastsInstallAndUninstall() throws {
  @MainActor final class Flag {
    var value = false
  }
  let settings = makeSettings()
  let runner = FakeRunner()
  let clock = FakeClock()
  let installed = Flag()

  let monitor = HealthMonitor(
    settings: settings, runner: runner, clock: clock, podcastsInstalled: { installed.value })
  #expect(monitor.board.rows.map(\.tool) == [.relay, .store, .linernotes])

  installed.value = true
  monitor.refresh()
  #expect(monitor.board.rows.map(\.tool) == [.podcasts, .relay, .store, .linernotes])
  #expect(runner.isWaiting(for: "podcasts"))

  // Uninstalling while a podcasts status call is still in flight drops the stale answer.
  installed.value = false
  monitor.refresh()
  #expect(monitor.board.rows.map(\.tool) == [.relay, .store, .linernotes])
  runner.answer(
    containing: "podcasts",
    with: .exited(code: 0, output: try snapshotJSON(), errorTail: ""))
  #expect(monitor.board.rows.map(\.tool) == [.relay, .store, .linernotes])
}

@Test func serviceCommandsBuildPodcastsInstallAndUninstall() throws {
  let settings = makeSettings()
  #expect(ServiceRole.podcasts.displayName == "Podcasts")

  let defaultInstall = try ServiceCommands.podcastsInstall(
    settings: settings, draft: PodcastsServiceDraft()
  ).get()
  #expect(defaultInstall.arguments == ["/repo/listensmith.py", "podcasts", "install"])
  #expect(defaultInstall.timeoutSeconds == ServiceCommands.monitorInstallTimeoutSeconds)

  let customInstall = try ServiceCommands.podcastsInstall(
    settings: settings,
    draft: PodcastsServiceDraft(storePortText: "48001", relayPortText: "48002")
  ).get()
  #expect(
    customInstall.arguments == [
      "/repo/listensmith.py", "podcasts", "install", "--store-port=48001", "--relay-port=48002",
    ])

  #expect(
    ServiceCommands.podcastsInstall(
      settings: settings, draft: PodcastsServiceDraft(storePortText: "0"))
      == .failure(.invalidPort))
  #expect(
    ServiceCommands.podcastsInstall(
      settings: settings, draft: PodcastsServiceDraft(relayPortText: "70000"))
      == .failure(.invalidPort))
  #expect(
    ServiceCommands.podcastsInstall(
      settings: settings, draft: PodcastsServiceDraft(storePortText: "bad\0"))
      == .failure(.nulByte))

  let uninstall = ServiceCommands.podcastsUninstall(settings: settings)
  #expect(uninstall.arguments == ["/repo/listensmith.py", "podcasts", "uninstall"])
}
