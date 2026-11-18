import Foundation

/// Why a status answer was refused.
public enum HealthReportError: Error, Equatable {
  /// The answer names a format this app does not read.
  case unsupportedFormat(Int)
  /// The answer's exit code is not 0, 1, or 2.
  case badExitCode(Int)
}

/// One label and value row of a status answer, sent as a two-string JSON array.
public struct StatusRow: Equatable, Sendable, Decodable {
  /// The row's label, such as "listens".
  public let label: String
  /// The row's value, such as "1200".
  public let value: String

  /// A row from its two parts.
  public init(label: String, value: String) {
    self.label = label
    self.value = value
  }

  /// A row from a JSON array of exactly two strings.
  public init(from decoder: any Decoder) throws {
    var pair = try decoder.unkeyedContainer()
    label = try pair.decode(String.self)
    value = try pair.decode(String.self)
    guard pair.isAtEnd else {
      throw DecodingError.dataCorruptedError(
        in: pair, debugDescription: "a row is exactly two strings")
    }
  }
}

/// One reason a tool gave for its verdict.
public struct StatusReason: Equatable, Sendable, Decodable {
  /// The reason's kind, such as "needs attention".
  public let kind: String
  /// What the reason says.
  public let text: String
}

/// One tool's `status --json` answer: its verdict, rows, and reasons.
public struct HealthReport: Equatable, Sendable, Decodable {
  /// The one status format this app reads.
  public static let supportedFormat = 1
  /// The exit codes a status answer may carry: healthy, needs attention, cannot judge.
  public static let exitCodes = 0...2

  /// The answer's format.
  public let format: Int
  /// The tool that answered: scrobbler, relay, store, or linernotes.
  public let tool: String
  /// The exit code the text form gives: 0 healthy, 1 needs attention, 2 not installed or
  /// cannot judge.
  public let exitCode: Int
  /// The verdict line, lower case.
  public let verdict: String
  /// The first reason's text, or "healthy".
  public let summary: String
  /// The text form's rows, in order.
  public let rows: [StatusRow]
  /// The text form's reasons, in order.
  public let reasons: [StatusReason]

  enum CodingKeys: String, CodingKey {
    case format, tool, verdict, summary, rows, reasons
    case exitCode = "exit_code"
  }

  /// The answer in `data`, checked: a supported format and an exit code of 0, 1, or 2.
  public static func decode(_ data: Data) throws -> HealthReport {
    let report = try JSONDecoder().decode(HealthReport.self, from: data)
    guard report.format == supportedFormat else {
      throw HealthReportError.unsupportedFormat(report.format)
    }
    guard exitCodes.contains(report.exitCode) else {
      throw HealthReportError.badExitCode(report.exitCode)
    }
    return report
  }
}
