import Foundation
import MenubarKitCore

/// Start at login's command and failure line: `listensmith.py monitor enable|disable`,
/// through the kit's `LoginToggle`.
public enum LoginSwitchCommands {
  /// `<python> <listensmith> monitor enable|disable`, under the kit's
  /// `agentSwitchLimitSeconds`: one stopped partway leaves the agent half switched.
  public static func command(_ settings: MonitorSettings, turnOn: Bool) -> Command {
    LoginToggle.command(
      python: settings.python, prefix: [settings.listensmith, "monitor"],
      turnOn: turnOn, timeoutSeconds: agentSwitchLimitSeconds)
  }

  /// The switch's failure line, or nil when it took: the command prints its reason as its
  /// first output line, so that line leads, else standard error's last line, else the exit
  /// code.
  public static func failure(for outcome: CommandOutcome) -> String? {
    switch outcome {
    case .exited(let code, let output, let errorTail):
      guard code != 0 else { return nil }
      let text = String(bytes: output, encoding: .utf8) ?? ""
      let first = text.split(whereSeparator: \.isNewline).first.map(String.init)
      return first ?? (errorTail.isEmpty ? nil : errorTail) ?? MenuText.exitCode(code)
    case .timedOut:
      return MenuText.timedOut
    case .couldNotStart(let reason):
      return MenuText.couldNotStart(reason)
    }
  }
}
