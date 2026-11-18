import Foundation
import Testing

@testable import MonitorCore

/// The controller's fakes, kept together so one test can drive all three.
@MainActor
private struct Rig {
  let runner = FakeRunner()
  let source = FakeEventSource()
  let clock = FakeClock()
  let fetcher = FakeFetcher()
  let store = FakePreferenceStore()

  /// A controller over these fakes, loaded with `settings`.
  func controller(_ settings: SettingsLoad = .loaded(Sample.settings)) -> MonitorController {
    MonitorController(
      settings: settings, runner: runner, source: source, clock: clock, fetcher: fetcher,
      preferences: store, hostName: Sample.hostName)
  }
}

@MainActor
@Test func startingRunsTheHealthChecksAndTheStream() {
  let rig = Rig()
  let controller = rig.controller()
  controller.start()
  #expect(rig.runner.commands.count == 4)
  #expect(rig.source.connections.count == 1)
}

@MainActor
@Test func openingTheMenuRefreshesHealth() {
  let rig = Rig()
  let controller = rig.controller()
  controller.start()
  rig.runner.answerAll { _ in .timedOut }
  controller.menuOpened()
  #expect(rig.runner.commands.count == 8)
  rig.runner.answerAll { _ in .timedOut }
  controller.refreshHealth()
  #expect(rig.runner.commands.count == 12)
}

@MainActor
@Test func theMenuShowsTheStreamsViewCountingOn() throws {
  let rig = Rig()
  let controller = rig.controller()
  var changes = 0
  controller.onChange = { changes += 1 }
  controller.start()
  rig.source.send(Sample.playingFrame)
  rig.runner.answer(containing: "relay", with: .timedOut)
  #expect(changes == 1)  // the frame; the timeout is held for its recheck
  rig.clock.advance(by: 18)
  rig.runner.answer(containing: "relay", with: .timedOut)  // the recheck's answer
  #expect(changes == 2)
  guard case .ready(let ready) = controller.menu().content,
    case .track(let line) = ready.nowPlaying
  else {
    Issue.record("a playing view should show its track")
    return
  }
  #expect(line.elapsedText == "2:00")
  #expect(controller.statusSections()[1].problem == "the status command timed out")
}

@MainActor
@Test func missingSettingsGiveAOneRowMenuAndRunNothing() {
  let rig = Rig()
  let controller = rig.controller(.failed(.missing))
  controller.start()
  controller.menuOpened()
  controller.refreshHealth()
  controller.stop()
  #expect(rig.runner.commands.isEmpty)
  #expect(rig.source.connections.isEmpty)
  #expect(controller.menu() == MenuModel.unconfigured(.missing))
  #expect(controller.statusSections().isEmpty)
}

@MainActor
@Test func stoppingStopsBoth() {
  let rig = Rig()
  let controller = rig.controller()
  controller.start()
  controller.stop()
  #expect(rig.clock.repeatingPeriods.isEmpty)
  #expect(rig.source.connections[0].handle.canceled)
}

@MainActor
@Test func aHealthLightChangeReachesTheController() {
  let rig = Rig()
  let controller = rig.controller()
  var lit: [Tool] = []
  controller.onLightChange = { lit.append($0.tool) }
  controller.start()
  rig.runner.answer(
    containing: "store", with: .exited(code: 0, output: Sample.status("store", exit: 0)))
  #expect(lit == [.store])
}
