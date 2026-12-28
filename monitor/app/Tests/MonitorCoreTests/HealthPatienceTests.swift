import Foundation
import Testing

import struct MenubarKitCore.Acknowledgments
import enum MenubarKitCore.CommandOutcome
import let MenubarKitCore.agentSwitchLimitSeconds
import let MenubarKitCore.defaultPatienceSeconds

@testable import MonitorCore

// A slow status command says nothing about its tool: the row keeps its last answer, good or
// bad, and only an hour awake without one lights the dot.

/// A monitor over fakes whose wall clock starts at an invented 9:00 AM and moves with the
/// fake clock.
@MainActor
private struct SlowRig {
  let runner = FakeRunner()
  let clock = FakeClock()
  let monitor: HealthMonitor

  init() {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = TimeZone(secondsFromGMT: 0)!
    let clock = clock
    monitor = HealthMonitor(
      settings: Sample.settings, runner: runner, clock: clock,
      date: { Date(timeIntervalSince1970: 9 * 3600 + clock.now) }, calendar: calendar)
    monitor.start()
  }

  /// The store's row as shown.
  var store: HealthRow { monitor.board.row(for: .store) }

  /// Answer the store's running command with `outcome`.
  func answer(_ outcome: CommandOutcome) {
    runner.answer(containing: "store", with: outcome)
  }

  /// Let `seconds` pass, then answer the store's next command with `outcome`.
  func later(_ seconds: Double, _ outcome: CommandOutcome) {
    clock.advance(by: seconds)
    answer(outcome)
  }

  /// Show a bad answer: the first is held, so the recheck repeats it.
  func showBad() {
    answer(bad)
    later(HealthMonitor.recheckSeconds, bad)
  }
}

/// A store answer with exit `code`.
private func answered(_ code: Int, _ summary: String = "healthy") -> CommandOutcome {
  .exited(
    code: Int32(code), output: Sample.status("store", exit: code, summary: summary), errorTail: "")
}

private let good = answered(0)
private let bad = answered(1, "queue is stuck")
/// Both ways a check is slow: its own answer says so, or the app's limit ends it.
private let slowOutcomes = [CommandOutcome.timedOut, answered(75, "launchctl ran out of time")]

@Test func theLimitsOutlastWhatTheyHold() {
  #expect(StatusCommands.timeoutSeconds == 60)
  let toggle = LoginSwitchCommands.command(Sample.settings, turnOn: false)
  #expect(toggle.timeoutSeconds == agentSwitchLimitSeconds)
}

@Test func onlyATimeoutIsSlow() {
  for outcome in slowOutcomes {
    #expect(HealthJudge.answer(for: .store, outcome: outcome) == nil)
  }
  // An exit of 75 whose output is no answer for this tool is a fault, not slowness.
  let garbled = CommandOutcome.exited(code: 75, output: Data("oops".utf8), errorTail: "")
  #expect(HealthJudge.answer(for: .store, outcome: garbled)?.light == .unknown)
  #expect(HealthJudge.answer(for: .relay, outcome: slowOutcomes[1])?.light == .unknown)
}

@Test func anAnswerWithTheTimeoutMarkDecodes() throws {
  let output = """
    {"format": 1, "tool": "store", "exit_code": 75, "verdict": "cannot judge",
     "summary": "slow", "rows": [],
     "reasons": [{"kind": "cannot judge", "text": "slow", "timed_out": true}]}
    """
  let report = try HealthReport.decode(Data(output.utf8))
  #expect(report.exitCode == HealthReport.timedOutExitCode)
  #expect(report.reasons == [StatusReason(kind: "cannot judge", text: "slow", timedOut: true)])
}

@MainActor
@Test func aSlowCheckKeepsAGoodAnswerWithItsTimeAndNoDot() {
  for outcome in slowOutcomes {
    let rig = SlowRig()
    rig.answer(good)
    rig.later(60, outcome)
    #expect(rig.store.light == .good)
    #expect(rig.store.detail == "healthy, as of 9:00 AM")
    #expect(rig.store.report?.exitCode == 0)
    #expect(rig.store.help == "healthy, as of 9:00 AM; slow to answer, so this is its last answer")
    #expect(!rig.monitor.board.needsAttention(Acknowledgments()))
    #expect(rig.clock.onceDelays.isEmpty)  // slowness asks for no recheck
    let section = StatusSection(row: rig.store)
    #expect(section.verdict == "healthy, as of 9:00 AM")
    #expect(section.problem == nil)
    #expect(section.note == rig.store.note)
  }
}

@MainActor
@Test func aSlowCheckKeepsAFailureAndItsDot() {
  let rig = SlowRig()
  rig.showBad()
  rig.later(55, .timedOut)
  #expect(rig.store.light == .attention)
  #expect(rig.store.detail == "queue is stuck, as of 9:00 AM")
  #expect(rig.monitor.board.needsAttention(Acknowledgments()))
  #expect(StatusSection(row: rig.store).verdict == "needs attention, as of 9:00 AM")
}

@MainActor
@Test func aHeldAnswerTheAppCouldNotUseStillSaysWhy() {
  let rig = SlowRig()
  let broken = CommandOutcome.couldNotStart("no such file")
  rig.answer(broken)
  rig.later(HealthMonitor.recheckSeconds, broken)
  rig.later(55, .timedOut)
  #expect(rig.store.light == .unknown)
  #expect(rig.store.problem == "the status command could not start: no such file")
  #expect(rig.store.help?.hasPrefix("the status command could not start") == true)
  #expect(StatusSection(row: rig.store).verdict == "cannot judge, as of 9:00 AM")
}

@MainActor
@Test func aSlowRecheckShowsTheBadAnswerItWasToSettle() {
  let rig = SlowRig()
  rig.answer(bad)
  #expect(rig.store.light == .pending)
  rig.later(HealthMonitor.recheckSeconds, .timedOut)
  #expect(rig.store.light == .attention)
}

@MainActor
@Test func aCheckThatNeverAnsweredWaitsQuietly() {
  let rig = SlowRig()
  rig.answer(.timedOut)
  #expect(rig.store.light == .waiting)
  #expect(rig.store.light.kitLight == .waiting)
  #expect(rig.store.detail == "waiting to answer")
  #expect(!rig.monitor.board.needsAttention(Acknowledgments()))
  #expect(rig.clock.onceDelays.isEmpty)
}

@MainActor
@Test func anHourWithoutAnAnswerNeedsALook() {
  let rig = SlowRig()
  rig.answer(good)
  var seen: [Light] = []
  rig.monitor.onLightChange = { seen.append($0.light) }
  rig.later(defaultPatienceSeconds - 60, .timedOut)
  #expect(rig.store.light == .good)
  rig.later(60, .timedOut)
  #expect(rig.store.light == .attention)
  #expect(rig.store.detail == "no answer for 1 h")
  #expect(rig.store.problem == "no answer for 1 h; it last answered at 9:00 AM")
  #expect(rig.store.report?.exitCode == 0)
  #expect(StatusSection(row: rig.store).verdict == "no answer for 1 h")
  #expect(rig.monitor.board.needsAttention(Acknowledgments()))
  #expect(seen == [.attention])
  // Overdue or not, only a problem gives a row that is not slow its own hover text.
  #expect(rig.store.help == rig.store.problem)
  rig.later(60, good)
  #expect(rig.store.light == .good)
  #expect(rig.store.help == nil)
}

@MainActor
@Test func anOverdueFailureKeepsItsWords() {
  let rig = SlowRig()
  rig.showBad()
  rig.later(defaultPatienceSeconds, .timedOut)
  #expect(rig.store.light == .attention)
  // The failure leads: the menu cuts a long row at its end.
  #expect(rig.store.detail == "queue is stuck, no answer for 1 h")
  #expect(rig.store.help == "no answer for 1 h; it last answered at 9:00 AM: queue is stuck")
  let section = StatusSection(row: rig.store)
  #expect(section.verdict == rig.store.detail)
  #expect(section.problem == rig.store.help)
}

@MainActor
@Test func anOverdueUnusableAnswerKeepsWhy() {
  let rig = SlowRig()
  let broken = CommandOutcome.couldNotStart("no such file")
  rig.answer(broken)
  rig.later(HealthMonitor.recheckSeconds, broken)
  rig.later(defaultPatienceSeconds, .timedOut)
  #expect(rig.store.detail == "cannot judge, no answer for 1 h")
  #expect(rig.store.help?.hasSuffix(": the status command could not start: no such file") == true)
}

@MainActor
@Test func anHourOfWaitingNeedsALookToo() {
  let rig = SlowRig()
  rig.answer(.timedOut)
  rig.later(2 * defaultPatienceSeconds, .timedOut)
  #expect(rig.store.light == .attention)
  #expect(rig.store.problem == "no answer for 2 h; it has not answered since the app started")
}
