import Foundation
import MenubarKitCore
import Testing

@testable import MonitorCore

@Test func formatsActionOutcomesAndOutputLogs() {
  let okMulti = LinernotesActionCommands.outcomeMessage(
    label: "Bulk fetch",
    outcome: .exited(code: 0, output: Data("line 1\ndone: 3 sure\n".utf8), errorTail: ""))
  #expect(okMulti.0 == "Bulk fetch: done: 3 sure")
  #expect(!okMulti.1)

  let okEmpty = LinernotesActionCommands.outcomeMessage(
    label: "Catch-up",
    outcome: .exited(code: 0, output: Data([0xFF]), errorTail: ""))
  #expect(okEmpty.0 == "Catch-up completed.")
  #expect(!okEmpty.1)

  let failWithErr = LinernotesActionCommands.outcomeMessage(
    label: "Fetch",
    outcome: .exited(code: 1, output: Data(), errorTail: "ERROR: not found\n"))
  #expect(failWithErr.0 == "Fetch failed: ERROR: not found")
  #expect(failWithErr.1)

  let failNoErr = LinernotesActionCommands.outcomeMessage(
    label: "Fetch",
    outcome: .exited(code: 2, output: Data(), errorTail: "  "))
  #expect(failNoErr.0 == "Fetch failed (exit 2)")
  #expect(failNoErr.1)

  let timedOut = LinernotesActionCommands.outcomeMessage(label: "Bulk fetch", outcome: .timedOut)
  #expect(timedOut.0 == "Bulk fetch timed out.")
  #expect(timedOut.1)

  let noStart = LinernotesActionCommands.outcomeMessage(
    label: "Bulk fetch", outcome: .couldNotStart("missing python"))
  #expect(noStart.0 == "Bulk fetch could not start: missing python")
  #expect(noStart.1)

  #expect(
    LinernotesActionCommands.formatOutputLog(
      outcome: .exited(code: 0, output: Data("out\n".utf8), errorTail: "err\n"))
      == "out\n\nstderr:\nerr")
  #expect(
    LinernotesActionCommands.formatOutputLog(
      outcome: .exited(code: 0, output: Data("out\n".utf8), errorTail: "")) == "out")
  #expect(
    LinernotesActionCommands.formatOutputLog(
      outcome: .exited(code: 1, output: Data(), errorTail: "err\n")) == "stderr:\nerr")
  #expect(
    LinernotesActionCommands.formatOutputLog(
      outcome: .exited(code: 0, output: Data([0xFF]), errorTail: "")) == "(exit 0, no output)")
  #expect(
    LinernotesActionCommands.formatOutputLog(outcome: .timedOut) == "Command timed out.")
  #expect(
    LinernotesActionCommands.formatOutputLog(outcome: .couldNotStart("boom"))
      == "Could not start: boom")
}
