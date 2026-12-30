import Foundation
import enum MenubarKitCore.CommandOutcome

/// Outcome banner and log formatters for `linernotes` action commands.
extension LinernotesActionCommands {
  /// Format a concise `(message, isError)` status banner from a command `outcome`.
  public static func outcomeMessage(label: String, outcome: CommandOutcome) -> (String, Bool) {
    switch outcome {
    case .exited(0, let output, _):
      let text = (String(bytes: output, encoding: .utf8) ?? "")
        .trimmingCharacters(in: .whitespacesAndNewlines)
      if let lastLine = text.split(whereSeparator: \.isNewline).last {
        return ("\(label): \(lastLine)", false)
      }
      return ("\(label) completed.", false)
    case .exited(let code, _, let errorTail):
      let trimmed = errorTail.trimmingCharacters(in: .whitespacesAndNewlines)
      let detail = trimmed.isEmpty ? " (exit \(code))" : ": \(trimmed)"
      return ("\(label) failed\(detail)", true)
    case .timedOut:
      return ("\(label) timed out.", true)
    case .couldNotStart(let reason):
      return ("\(label) could not start: \(reason)", true)
    }
  }

  /// Format full stdout/stderr text for the output log box.
  public static func formatOutputLog(outcome: CommandOutcome) -> String {
    switch outcome {
    case .exited(let code, let output, let errorTail):
      let stdout = (String(bytes: output, encoding: .utf8) ?? "")
        .trimmingCharacters(in: .whitespacesAndNewlines)
      let stderr = errorTail.trimmingCharacters(in: .whitespacesAndNewlines)
      switch (stdout.isEmpty, stderr.isEmpty) {
      case (false, false): return "\(stdout)\n\nstderr:\n\(stderr)"
      case (false, true): return stdout
      case (true, false): return "stderr:\n\(stderr)"
      case (true, true): return "(exit \(code), no output)"
      }
    case .timedOut:
      return "Command timed out."
    case .couldNotStart(let reason):
      return "Could not start: \(reason)"
    }
  }
}
