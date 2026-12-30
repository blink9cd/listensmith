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

private func cStatusJSON(
  exitCode: Int = 0,
  summary: String = "healthy",
  reasons: [[String: Any]] = []
) throws -> Data {
  let dict: [String: Any] = [
    "format": 1,
    "tool": "apple-music",
    "exit_code": exitCode,
    "verdict": exitCode == 0 ? "healthy" : "needs attention",
    "summary": summary,
    "rows": [],
    "reasons": reasons,
  ]
  return try JSONSerialization.data(withJSONObject: dict)
}

@Test func healthJudgeDecodesStandardAppleMusicCStatusJSON() throws {
  #expect(Tool.appleMusic.rawValue == "apple-music")
  #expect(Tool.appleMusic.displayName == "Apple Music")

  let okRow = try #require(
    HealthJudge.answer(
      for: .appleMusic,
      outcome: .exited(code: 0, output: try cStatusJSON(), errorTail: "")))
  #expect(okRow.light == .good)
  #expect(okRow.problems.isEmpty)

  let deniedReason: [String: Any] = [
    "kind": "needs attention",
    "text": "automation permission denied",
    "cause": "automation-denied",
  ]
  let degradedRow = try #require(
    HealthJudge.answer(
      for: .appleMusic,
      outcome: .exited(
        code: 1,
        output: try cStatusJSON(
          exitCode: 1,
          summary: "automation denied",
          reasons: [deniedReason]),
        errorTail: "")))
  #expect(degradedRow.light == .attention)
  #expect(degradedRow.problems.map(\.id) == ["apple-music: automation-denied"])
}

@Test @MainActor func healthMonitorTracksOptionalAppleMusicInstallAndUninstall() throws {
  @MainActor final class Flag {
    var value = false
  }
  let settings = makeSettings()
  let runner = FakeRunner()
  let clock = FakeClock()
  let installed = Flag()

  let monitor = HealthMonitor(
    settings: settings, runner: runner, clock: clock,
    appleMusicInstalled: { installed.value })
  #expect(monitor.board.rows.map(\.tool) == [.relay, .store, .linernotes])

  installed.value = true
  monitor.refresh()
  #expect(monitor.board.rows.map(\.tool) == [.appleMusic, .relay, .store, .linernotes])
  #expect(runner.isWaiting(for: "apple-music"))

  // Uninstalling while an apple-music status call is still in flight drops the stale answer.
  installed.value = false
  monitor.refresh()
  #expect(monitor.board.rows.map(\.tool) == [.relay, .store, .linernotes])
  runner.answer(
    containing: "apple-music",
    with: .exited(code: 0, output: try cStatusJSON(), errorTail: ""))
  #expect(monitor.board.rows.map(\.tool) == [.relay, .store, .linernotes])
}

@Test func serviceCommandsBuildAppleMusicInstallAndUninstall() throws {
  let settings = makeSettings()
  #expect(ServiceRole.appleMusic.displayName == "Apple Music")

  let defaultInstall = try ServiceCommands.appleMusicInstall(
    settings: settings, draft: AppleMusicServiceDraft()
  ).get()
  #expect(defaultInstall.arguments == ["/repo/listensmith.py", "apple-music", "install"])
  #expect(defaultInstall.timeoutSeconds == ServiceCommands.monitorInstallTimeoutSeconds)

  let customInstall = try ServiceCommands.appleMusicInstall(
    settings: settings,
    draft: AppleMusicServiceDraft(storePortText: "48001", relayPortText: "48002")
  ).get()
  #expect(
    customInstall.arguments == [
      "/repo/listensmith.py", "apple-music", "install", "--store-port=48001", "--relay-port=48002",
    ])

  #expect(
    ServiceCommands.appleMusicInstall(
      settings: settings, draft: AppleMusicServiceDraft(storePortText: "0"))
      == .failure(.invalidPort))
  #expect(
    ServiceCommands.appleMusicInstall(
      settings: settings, draft: AppleMusicServiceDraft(relayPortText: "70000"))
      == .failure(.invalidPort))
  #expect(
    ServiceCommands.appleMusicInstall(
      settings: settings, draft: AppleMusicServiceDraft(storePortText: "bad\0"))
      == .failure(.nulByte))

  let uninstall = ServiceCommands.appleMusicUninstall(settings: settings)
  #expect(uninstall.arguments == ["/repo/listensmith.py", "apple-music", "uninstall"])
  #expect(uninstall.timeoutSeconds == ServiceCommands.defaultTimeoutSeconds)
}
