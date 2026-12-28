import Foundation
import Testing

import struct MenubarKitCore.Acknowledgments
import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome

@testable import MonitorCore

/// A monitor over fakes, with the fakes, for one test.
@MainActor
private struct MonitorRig {
  let runner = FakeRunner()
  let clock = FakeClock()
  let monitor: HealthMonitor

  init(settings: MonitorSettings = Sample.settings) {
    monitor = HealthMonitor(settings: settings, runner: runner, clock: clock)
  }
}

/// A healthy answer to whichever tool `command` asks about.
private func healthyAnswer(_ command: Command) -> CommandOutcome {
  let line = command.arguments.joined(separator: " ")
  let tool = Tool.allCases.first { line.contains($0.rawValue) } ?? .store
  return .exited(code: 0, output: Sample.status(tool.rawValue, exit: 0), errorTail: "")
}

@MainActor
@Test func theIntervalIsSixtySeconds() {
  #expect(HealthMonitor.intervalSeconds == 60)
}

@MainActor
@Test func startingAsksEveryToolAtOnce() {
  let rig = MonitorRig()
  rig.monitor.start()
  #expect(rig.runner.commands.count == 4)
  #expect(rig.clock.repeatingPeriods == [60])
}

@MainActor
@Test func withoutAScrobblerItIsNeverAskedNorShown() {
  let rig = MonitorRig(settings: Sample.settingsWithoutScrobbler)
  rig.monitor.start()
  #expect(rig.runner.commands.count == 3)
  #expect(rig.runner.commands.allSatisfy { !$0.arguments.contains("/opt/sample/scrobbler.py") })
  #expect(rig.monitor.board.rows.map(\.tool) == [.relay, .store, .linernotes])
  rig.runner.answerAll(with: healthyAnswer)
  #expect(rig.monitor.board.rows.allSatisfy { $0.light == .good })
  #expect(!rig.monitor.board.needsAttention(Acknowledgments()))
}

@MainActor
@Test func healthRefreshesEverySixtySeconds() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answerAll(with: healthyAnswer)
  rig.clock.advance(by: 59)
  #expect(rig.runner.commands.count == 4)
  rig.clock.advance(by: 1)
  #expect(rig.runner.commands.count == 8)
}

@MainActor
@Test func aToolStillAnsweringIsNotAskedAgain() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answer(
    containing: "store", with: healthyAnswer(Sample.settings.statusCommand(for: .store)!))
  rig.monitor.refresh()
  #expect(rig.runner.commands.count == 5)
  #expect(rig.runner.commands.last?.arguments.contains("store") == true)
}

@MainActor
@Test func eachAnswerUpdatesTheBoardAndSaysSo() {
  let rig = MonitorRig()
  var changes = 0
  rig.monitor.onChange = { changes += 1 }
  rig.monitor.start()
  rig.runner.answer(containing: "relay", with: .couldNotStart("gone"))
  #expect(changes == 0)  // held for the recheck
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "relay", with: .couldNotStart("gone"))
  #expect(changes == 1)
  #expect(rig.monitor.board.row(for: .relay).problem == "the status command could not start: gone")
  rig.runner.answerAll(with: healthyAnswer)
  #expect(changes == 4)
  #expect(rig.monitor.board.rows.filter { $0.light == .good }.count == 3)
}

@MainActor
@Test func stoppingCancelsTheTimer() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answerAll(with: healthyAnswer)
  rig.monitor.stop()
  #expect(rig.clock.repeatingPeriods.isEmpty)
  rig.clock.advance(by: 120)
  #expect(rig.runner.commands.count == 4)
}

@MainActor
@Test func startingTwiceKeepsOneTimer() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.monitor.start()
  #expect(rig.clock.repeatingPeriods == [60])
}

/// An unhealthy answer from `tool`.
private func badAnswer(_ tool: Tool) -> CommandOutcome {
  .exited(code: 1, output: Sample.status(tool.rawValue, exit: 1, summary: "busy"), errorTail: "")
}

/// A healthy answer from `tool`.
private func goodAnswer(_ tool: Tool) -> CommandOutcome {
  .exited(code: 0, output: Sample.status(tool.rawValue, exit: 0), errorTail: "")
}

@MainActor
@Test func theRecheckWaitsFiveSeconds() {
  #expect(HealthMonitor.recheckSeconds == 5)
}

@MainActor
@Test func aFirstBadAnswerIsHeldAndAHealthyRecheckNeverLightsTheDot() {
  let rig = MonitorRig()
  var lights: [Light] = []
  rig.monitor.onLightChange = { lights.append($0.light) }
  rig.monitor.start()
  rig.runner.answerAll(with: healthyAnswer)
  rig.clock.advance(by: HealthMonitor.intervalSeconds)
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  #expect(rig.monitor.board.row(for: .store).light == .good)
  #expect(!rig.monitor.board.needsAttention(Acknowledgments()))
  #expect(rig.clock.onceDelays == [HealthMonitor.recheckSeconds])
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.last?.arguments.contains("store") == true)
  rig.runner.answer(containing: "store", with: goodAnswer(.store))
  #expect(!rig.monitor.board.needsAttention(Acknowledgments()))
  #expect(lights == [.good, .good, .good, .good])
}

@MainActor
@Test func aSecondBadAnswerLightsTheDot() {
  let rig = MonitorRig()
  var changed: [Tool] = []
  rig.monitor.onLightChange = { changed.append($0.tool) }
  rig.monitor.start()
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  #expect(rig.monitor.board.row(for: .store).light == .pending)
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  #expect(rig.monitor.board.row(for: .store).light == .attention)
  #expect(rig.monitor.board.needsAttention(Acknowledgments()))
  #expect(changed == [.store])
}

@MainActor
@Test func aRowAlreadyLitTakesTheSameFailureAtOnceAndHoldsANewOne() {
  let rig = MonitorRig()
  var lightChanges = 0
  rig.monitor.onLightChange = { _ in lightChanges += 1 }
  rig.monitor.start()
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  rig.monitor.refresh()
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  #expect(rig.clock.onceDelays.count == 1)
  // A failure the row did not have may be a moment's: asked again before it shows.
  rig.monitor.refresh()
  rig.runner.answer(containing: "store", with: .couldNotStart("gone"))
  #expect(rig.monitor.board.row(for: .store).light == .attention)
  #expect(rig.clock.onceDelays.count == 2)
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "store", with: .couldNotStart("gone"))
  #expect(rig.monitor.board.row(for: .store).light == .unknown)
  #expect(lightChanges == 2)
}

@MainActor
@Test func anAnswerFromAnotherAskSettlesTheHoldAndCancelsTheRecheck() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  rig.monitor.refresh()  // the menu opened before the recheck was due
  rig.runner.answer(containing: "store", with: goodAnswer(.store))
  #expect(rig.monitor.board.row(for: .store).light == .good)
  let asked = rig.runner.commands.count
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.count == asked)
}

@MainActor
@Test func aRecheckDueWhileTheToolIsStillAnsweringAsksNothingMore() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  rig.monitor.refresh()
  let asked = rig.runner.commands.count
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.count == asked)
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  #expect(rig.monitor.board.row(for: .store).light == .attention)
}

@MainActor
@Test func stoppingCancelsAPendingRecheck() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  rig.monitor.stop()
  let asked = rig.runner.commands.count
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.count == asked)
}

@MainActor
@Test func anAnswerArrivingAfterStopArmsNoRecheckButIsShown() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.monitor.stop()
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  let asked = rig.runner.commands.count
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.count == asked)
  // Still reported, as any command already running does.
  #expect(rig.monitor.board.row(for: .store).light == .attention)
}

@MainActor
@Test func startingAgainAfterStopHoldsAnAnswerForItsRecheckOnceMore() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.monitor.stop()
  rig.monitor.start()
  rig.runner.answer(containing: "store", with: badAnswer(.store))
  #expect(rig.monitor.board.row(for: .store).light == .pending)
  let asked = rig.runner.commands.count
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.count == asked + 1)
}
