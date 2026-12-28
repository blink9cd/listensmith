import Foundation

import struct MenubarKitCore.Acknowledgments
import enum MenubarKitCore.CommandOutcome

@testable import MonitorCore

/// One reason as a tool's `status --json` writes it.
struct Said {
  var text: String
  var kind = "needs attention"
  var cause: String?
  var causes: [String]?
  var late = false
  var partial = false

  var json: String {
    var fields = ["\"kind\": \"\(kind)\"", "\"text\": \"\(text)\""]
    if let cause { fields.append("\"cause\": \"\(cause)\"") }
    if let causes {
      let listed = causes.map { "\"\($0)\"" }.joined(separator: ", ")
      fields.append("\"causes\": [\(listed)]")
    }
    if late { fields.append("\"timed_out\": true") }
    if partial { fields.append("\"partial\": true") }
    return "{\(fields.joined(separator: ", "))}"
  }
}

/// `tool`'s answer with exit `code`, giving `reasons`.
func answer(_ tool: Tool, _ code: Int, _ reasons: [Said]) -> CommandOutcome {
  let json = """
    {"format": 1, "tool": "\(tool.rawValue)", "exit_code": \(code), "verdict": "v",
     "summary": "\(reasons.first?.text ?? "healthy")", "rows": [],
     "reasons": [\(reasons.map(\.json).joined(separator: ", "))]}
    """
  return .exited(code: Int32(code), output: Data(json.utf8), errorTail: "")
}

/// A controller over fakes that asks only the relay, the store, and linernotes.
@MainActor
struct AcknowledgeRig {
  let runner = FakeRunner()
  let clock = FakeClock()
  let store = FakeAcknowledgmentStore()
  let controller: MonitorController

  init(store kept: Acknowledgments = Acknowledgments()) {
    store.kept = kept
    controller = MonitorController(
      settings: .loaded(Sample.settingsWithoutScrobbler), runner: runner,
      source: FakeEventSource(), clock: clock, fetcher: FakeFetcher(), poster: FakePoster(),
      tokens: FakeTokenReader(), preferences: FakePreferenceStore(),
      acknowledgmentStore: store, hostName: "studio.local")
    controller.start()
  }

  /// Give `tool`'s running command `outcome`, and its recheck too when one is armed.
  func give(_ outcome: CommandOutcome, to tool: Tool = .store) {
    let command = "\(tool.rawValue) status"
    runner.answer(containing: command, with: outcome)
    clock.advance(by: HealthMonitor.recheckSeconds)
    if runner.isWaiting(for: command) { runner.answer(containing: command, with: outcome) }
  }

  /// Ask again, and answer with `outcome`.
  func next(_ outcome: CommandOutcome, to tool: Tool = .store) {
    controller.refreshHealth()
    give(outcome, to: tool)
  }

  var ready: ReadyMenu {
    guard case .ready(let ready) = controller.menu().content else { fatalError("no menu") }
    return ready
  }
  var dot: Bool { controller.menu().attention }
  func line(_ tool: Tool = .store) -> HealthLine { ready.health.first { $0.tool == tool }! }
  func isQuiet(_ tool: Tool = .store) -> Bool { line(tool).isQuiet }
  func acknowledge(_ tool: Tool = .store) { controller.acknowledge([line(tool)]) }
}
