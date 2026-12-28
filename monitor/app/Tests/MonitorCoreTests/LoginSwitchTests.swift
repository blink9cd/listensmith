import Foundation
import Testing

import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome
import enum MenubarKitCore.LaunchdOverrides
import let MenubarKitCore.agentSwitchLimitSeconds

@testable import MonitorCore

/// Start at login's command builder, failure wording, and controller flow.
@Test func loginCommandUsesListensmithMonitorSubcommands() {
  let enable = LoginSwitchCommands.command(Sample.settings, turnOn: true)
  #expect(enable.executable == Sample.settings.python)
  #expect(enable.arguments == [Sample.settings.listensmith, "monitor", "enable"])
  #expect(enable.timeoutSeconds == agentSwitchLimitSeconds)

  let disable = LoginSwitchCommands.command(Sample.settings, turnOn: false)
  #expect(disable.executable == Sample.settings.python)
  #expect(disable.arguments == [Sample.settings.listensmith, "monitor", "disable"])
  #expect(disable.timeoutSeconds == agentSwitchLimitSeconds)
}

@Test func loginFailurePicksFirstOutputLineThenStderrThenExitCode() {
  #expect(LoginSwitchCommands.failure(for: .exited(code: 0, output: Data(), errorTail: "")) == nil)
  #expect(
    LoginSwitchCommands.failure(
      for: .exited(
        code: 2, output: Data("listensmith monitor: could not switch off: nope\nsecond\n".utf8),
        errorTail: "ERROR: nope")) == "listensmith monitor: could not switch off: nope")
  #expect(
    LoginSwitchCommands.failure(
      for: .exited(code: 2, output: Data(), errorTail: "ERROR: stderr tail"))
      == "ERROR: stderr tail")
  #expect(
    LoginSwitchCommands.failure(for: .exited(code: 2, output: Data([0xFF]), errorTail: ""))
      == "exit 2")
  #expect(
    LoginSwitchCommands.failure(for: .exited(code: 1, output: Data(), errorTail: "")) == "exit 1")
  #expect(LoginSwitchCommands.failure(for: .timedOut) == "timed out")
  #expect(
    LoginSwitchCommands.failure(for: .couldNotStart("no python")) == "could not start: no python")
}

/// The controller's fakes for Start at login tests, with a scripted uid and quit counter.
@MainActor
private final class LoginRig {
  let runner = FakeRunner()
  var quits = 0
  var changes = 0

  func controller(_ settings: SettingsLoad = .loaded(Sample.settings)) -> MonitorController {
    let made = MonitorController(
      settings: settings, runner: runner, source: FakeEventSource(), clock: FakeClock(),
      fetcher: FakeFetcher(), poster: FakePoster(), tokens: FakeTokenReader(),
      preferences: FakePreferenceStore(), acknowledgmentStore: FakeAcknowledgmentStore(),
      hostName: Sample.hostName, uid: 4242,
      quit: { [weak self] in self?.quits += 1 })
    made.onChange = { [weak self] in self?.changes += 1 }
    return made
  }
}

/// launchctl print-disabled output disabling `label`.
private func disabledOutput(_ label: String) -> Data {
  Data("disabled services = {\n\t\"\(label)\" => disabled\n}\n".utf8)
}

/// launchctl print-disabled output with no disabled labels.
private let enabledOutput = Data("disabled services = {\n}\n".utf8)

@MainActor
@Test func startAndMenuOpenedReadLaunchdOverridesAndKeepLastOnFailure() {
  let rig = LoginRig()
  let controller = rig.controller()
  controller.start()
  #expect(controller.canToggleLogin)
  #expect(controller.loginOn)
  #expect(rig.runner.commands.contains(LaunchdOverrides.command(uid: 4242)))

  rig.runner.answer(
    containing: "print-disabled",
    with: .exited(code: 0, output: disabledOutput(Layout.launchdLabel), errorTail: ""))
  #expect(!controller.loginOn)
  #expect(rig.changes == 1)

  // A failed read keeps the last known state and does not fire an extra change.
  controller.menuOpened()
  rig.runner.answer(containing: "print-disabled", with: .timedOut)
  #expect(!controller.loginOn)
  #expect(rig.changes == 1)

  // An unchanged read keeps the state without an extra change.
  controller.menuOpened()
  rig.runner.answer(
    containing: "print-disabled",
    with: .exited(code: 0, output: disabledOutput(Layout.launchdLabel), errorTail: ""))
  #expect(!controller.loginOn)
  #expect(rig.changes == 1)
}

@MainActor
@Test func togglingOffRunsDisableQuitsAndReadsBackBeforeClearingPending() {
  let rig = LoginRig()
  let controller = rig.controller()
  controller.toggleLogin()
  #expect(controller.loginPending)
  #expect(controller.loginFailure == nil)
  // A second toggle while pending is ignored.
  let count = rig.runner.commands.count
  controller.toggleLogin()
  #expect(rig.runner.commands.count == count)

  rig.runner.answer(
    containing: "disable",
    with: .exited(code: 0, output: Data("listensmith monitor: switched off\n".utf8), errorTail: ""))
  #expect(rig.quits == 1)
  #expect(controller.loginPending)

  rig.runner.answer(
    containing: "print-disabled",
    with: .exited(code: 0, output: disabledOutput(Layout.launchdLabel), errorTail: ""))
  #expect(!controller.loginOn)
  #expect(!controller.loginPending)
  #expect(controller.loginFailure == nil)
}

@MainActor
@Test func togglingOnRunsEnableDoesNotQuitAndClearsPending() {
  let rig = LoginRig()
  let controller = rig.controller()
  controller.start()
  rig.runner.answer(
    containing: "print-disabled",
    with: .exited(code: 0, output: disabledOutput(Layout.launchdLabel), errorTail: ""))
  #expect(!controller.loginOn)

  controller.toggleLogin()
  rig.runner.answer(
    containing: "enable",
    with: .exited(code: 0, output: Data("listensmith monitor: switched on\n".utf8), errorTail: ""))
  #expect(rig.quits == 0)
  rig.runner.answer(
    containing: "print-disabled",
    with: .exited(code: 0, output: enabledOutput, errorTail: ""))
  #expect(controller.loginOn)
  #expect(!controller.loginPending)
  #expect(controller.loginFailure == nil)
}

@MainActor
@Test func aFailedToggleRecordsTheFailureDoesNotQuitAndReadsBack() {
  let rig = LoginRig()
  let controller = rig.controller()
  controller.toggleLogin()
  rig.runner.answer(
    containing: "disable",
    with: .exited(
      code: 2, output: Data("listensmith monitor: could not switch off: refused\n".utf8),
      errorTail: "ERROR: refused"))
  #expect(rig.quits == 0)
  #expect(controller.loginFailure == "listensmith monitor: could not switch off: refused")
  rig.runner.answer(
    containing: "print-disabled",
    with: .exited(code: 0, output: enabledOutput, errorTail: ""))
  #expect(controller.loginOn)
  #expect(!controller.loginPending)
}

@MainActor
@Test func unconfiguredControllerDisablesToggleLoginButReadsOverrides() {
  let rig = LoginRig()
  let controller = rig.controller(.failed(.missing))
  #expect(!controller.canToggleLogin)
  controller.toggleLogin()
  #expect(rig.runner.commands.isEmpty)
  controller.start()
  #expect(rig.runner.commands == [LaunchdOverrides.command(uid: 4242)])
}
