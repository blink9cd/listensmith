// Pure validation, CLI command builders, and output parsers for store import, export,
// and contract record validation.
import Foundation

import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome

/// Validation error before running a store maintenance command.
public enum StoreMaintenanceError: Error, Equatable, Sendable, CustomStringConvertible {
  /// The supplied file or folder path was empty.
  case blankPath
  /// The supplied path contained an embedded NUL byte.
  case containsNUL

  /// User-facing explanation of the validation error.
  public var description: String {
    switch self {
    case .blankPath: "Enter a file or folder path"
    case .containsNUL: "Path cannot contain a NUL character"
    }
  }
}

/// One schema or size violation reported by `contract.py --record=<path> --json`.
public struct ContractFinding: Codable, Equatable, Sendable {
  /// Slash-separated JSON path of the failing field, or empty for document-level errors.
  public let path: String
  /// Human-readable reason the field or document failed validation.
  public let message: String

  /// Build a contract validation finding.
  public init(path: String, message: String) {
    self.path = path
    self.message = message
  }

  /// Formatted `path: message` line, omitting the prefix when `path` is empty.
  public var displayLine: String {
    path.isEmpty ? message : "\(path): \(message)"
  }
}

/// Decoded result of running `contract.py --record=<path> --json`.
public enum ContractValidationResult: Equatable, Sendable {
  /// The record satisfied the contract with zero findings.
  case valid
  /// The record failed validation with one or more structured findings.
  case invalid([ContractFinding])
  /// Validation could not complete (unreadable file, timeout, or bad output).
  case error(String)
}

/// Formatted status and combined output log for a store maintenance command.
public struct StoreMaintenanceOutput: Equatable, Sendable {
  /// Whether the command exited with status 0.
  public let succeeded: Bool
  /// Short one-line status banner text.
  public let summary: String
  /// Combined stdout/stderr text for the output log box.
  public let logText: String

  /// Build a formatted maintenance output.
  public init(succeeded: Bool, summary: String, logText: String) {
    self.succeeded = succeeded
    self.summary = summary
    self.logText = logText
  }
}

/// Pure command builders and outcome parsers for store import, export, and validation.
public enum StoreMaintenanceCommands {
  /// Generous timeout for large store import and export runs.
  public static let timeoutSeconds: Double = 300.0
  /// Timeout for validating a single JSON record against the contract.
  public static let validationTimeoutSeconds: Double = 30.0
  /// Selectable recent-play limits in the Store window's `Plays & Edit` tab.
  public static let recentLimitOptions: [Int] = [25, 50, 100, 250]
  /// Default recent-play limit in the Store window.
  public static let defaultRecentLimit = 50

  /// Validate `path` and build `listensmith store import --path=<path>`.
  public static func importCommand(
    settings: MonitorSettings, path: String
  ) -> Result<Command, StoreMaintenanceError> {
    cleanPath(path).map { clean in
      Command(
        executable: settings.python,
        arguments: [settings.listensmith, "store", "import", "--path=\(clean)"],
        timeoutSeconds: timeoutSeconds)
    }
  }

  /// Build `listensmith store export` (with `--if-due` when `ifDue` is true).
  public static func exportCommand(
    settings: MonitorSettings, ifDue: Bool = false
  ) -> Command {
    var arguments = [settings.listensmith, "store", "export"]
    if ifDue { arguments.append("--if-due") }
    return Command(
      executable: settings.python,
      arguments: arguments,
      timeoutSeconds: timeoutSeconds)
  }

  /// Validate `path` and build `contract/contract.py --record=<path> --json`.
  public static func validateRecordCommand(
    settings: MonitorSettings, path: String
  ) -> Result<Command, StoreMaintenanceError> {
    cleanPath(path).map { clean in
      let contractScript = URL(fileURLWithPath: settings.listensmith)
        .deletingLastPathComponent()
        .appendingPathComponent("contract/contract.py").path
      return Command(
        executable: settings.python,
        arguments: [contractScript, "--record=\(clean)", "--json"],
        timeoutSeconds: validationTimeoutSeconds)
    }
  }

  /// Decode the exit code and JSON output of `contract.py --record=<path> --json`.
  public static func decodeValidationFindings(
    _ outcome: CommandOutcome
  ) -> ContractValidationResult {
    switch outcome {
    case .exited(0, _, _):
      return .valid
    case .exited(1, let output, let errorTail):
      if let findings = try? JSONDecoder().decode([ContractFinding].self, from: output),
        !findings.isEmpty
      {
        return .invalid(findings)
      }
      let trimmed = errorTail.trimmingCharacters(in: .whitespacesAndNewlines)
      return .error(trimmed.isEmpty ? "Validation failed (exit 1)" : trimmed)
    case .exited(let code, _, let errorTail):
      let trimmed = errorTail.trimmingCharacters(in: .whitespacesAndNewlines)
      return .error(trimmed.isEmpty ? "Validation failed (exit \(code))" : trimmed)
    case .timedOut:
      return .error("Validation timed out")
    case .couldNotStart(let reason):
      return .error("Could not start validation: \(reason)")
    }
  }

  /// Format a store maintenance `CommandOutcome` into a status summary and output log.
  public static func formatOutcome(
    _ outcome: CommandOutcome, action: String
  ) -> StoreMaintenanceOutput {
    switch outcome {
    case .exited(0, let output, let errorTail):
      let combined = combinedOutput(stdout: output, stderr: errorTail)
      let logText = combined.isEmpty ? "\(action) completed with no output." : combined
      return StoreMaintenanceOutput(
        succeeded: true, summary: "\(action) succeeded.", logText: logText)
    case .exited(let code, let output, let errorTail):
      let summary = "\(action) failed (exit \(code))."
      let combined = combinedOutput(stdout: output, stderr: errorTail)
      return StoreMaintenanceOutput(
        succeeded: false, summary: summary, logText: combined.isEmpty ? summary : combined)
    case .timedOut:
      let message = "\(action) timed out."
      return StoreMaintenanceOutput(succeeded: false, summary: message, logText: message)
    case .couldNotStart(let reason):
      let message = "Could not start \(action.lowercased()): \(reason)"
      return StoreMaintenanceOutput(succeeded: false, summary: message, logText: message)
    }
  }

  /// Trim `raw` and reject empty or NUL-containing paths.
  private static func cleanPath(_ raw: String) -> Result<String, StoreMaintenanceError> {
    if raw.contains("\0") { return .failure(.containsNUL) }
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return .failure(.blankPath) }
    return .success(trimmed)
  }

  /// Combine non-empty trimmed stdout and stderr lines for display.
  private static func combinedOutput(stdout: Data, stderr: String) -> String {
    let outText = (String(bytes: stdout, encoding: .utf8) ?? "")
      .trimmingCharacters(in: .whitespacesAndNewlines)
    let errText = stderr.trimmingCharacters(in: .whitespacesAndNewlines)
    return [outText, errText].filter { !$0.isEmpty }.joined(separator: "\n")
  }
}
