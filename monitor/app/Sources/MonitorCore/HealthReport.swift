import Foundation

/// Why a status answer was refused.
public enum HealthReportError: Error, Equatable {
  /// The answer names a format this app does not read.
  case unsupportedFormat(Int)
  /// The answer's exit code is not one of `HealthReport.exitCodes`.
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
  /// The kind of a reason a person should act on; the other is "cannot judge".
  static let needsAttention = "needs attention"
  /// The kind of a reason when a check could not judge the service.
  static let cannotJudge = "cannot judge"

  /// The reason's kind, such as "needs attention".
  public let kind: String
  /// What the reason says.
  public let text: String
  /// What names the failure when the text moves by itself; nil when the text will do.
  public internal(set) var cause: String?
  /// One name for each failure behind the reason, when it speaks for several; nil or empty
  /// when its `cause` or its text will do, as in an older tool's answer.
  public internal(set) var causes: [String]?
  /// Whether the check behind it only ran out of time; nil when it did not.
  var timedOut: Bool?
  /// Whether other checks were not made because of it; nil when they were.
  var partial: Bool?

  /// Build a status reason directly (used by adapters translating non-C-status JSON).
  init(
    kind: String, text: String, cause: String? = nil, causes: [String]? = nil,
    timedOut: Bool? = nil, partial: Bool? = nil
  ) {
    self.kind = kind
    self.text = text
    self.cause = cause
    self.causes = causes
    self.timedOut = timedOut
    self.partial = partial
  }

  /// Whether the reason says only that a check was slow.
  var isLate: Bool { timedOut == true }
  /// Whether the check behind the reason, and those that hang on it, were all made.
  var checkedAll: Bool { !isLate && partial != true }

  enum CodingKeys: String, CodingKey {
    case kind, text, cause, causes, partial
    case timedOut = "timed_out"
  }
}

/// One tool's `status --json` answer: its verdict, rows, and reasons.
public struct HealthReport: Equatable, Sendable, Decodable {
  /// The one status format this app reads.
  public static let supportedFormat = 1
  /// The exit code of a check that only ran out of time. An older tool never sends it.
  public static let timedOutExitCode = 75
  /// The exit codes a status answer may carry: healthy, needs attention, cannot judge, and
  /// only out of time.
  public static let exitCodes: Set<Int> = [0, 1, 2, timedOutExitCode]

  /// The answer's format.
  public let format: Int
  /// The tool that answered: scrobbler, spotify, podcasts, relay, store, or linernotes.
  public let tool: String
  /// The exit code the text form gives: 0 healthy, 1 needs attention, 2 not installed or
  /// cannot judge, 75 only out of time.
  public let exitCode: Int
  /// The verdict line, lower case.
  public let verdict: String
  /// The text of a reason behind the exit code, or "healthy".
  public let summary: String
  /// The text form's rows, in order.
  public let rows: [StatusRow]
  /// The text form's reasons, in order.
  public let reasons: [StatusReason]
  /// The causes of failures that need nothing now and have not recovered, such as a lookup
  /// waiting for its retry; nil when there are none.
  var standing: [String]?

  enum CodingKeys: String, CodingKey {
    case format, tool, verdict, summary, rows, reasons, standing
    case exitCode = "exit_code"
  }

  /// Build a `HealthReport` directly (used by adapters translating non-C-status JSON).
  init(
    format: Int = supportedFormat, tool: String, exitCode: Int, verdict: String, summary: String,
    rows: [StatusRow], reasons: [StatusReason], standing: [String]? = nil
  ) {
    self.format = format
    self.tool = tool
    self.exitCode = exitCode
    self.verdict = verdict
    self.summary = summary
    self.rows = rows
    self.reasons = reasons
    self.standing = standing
  }

  /// The answer in `data`, checked: a supported format and one of `exitCodes`.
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
