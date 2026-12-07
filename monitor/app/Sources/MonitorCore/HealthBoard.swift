import Foundation
import MenubarKitCore

/// A health row's dot.
public enum Light: Sendable {
  /// Exit 0: healthy (green).
  case good
  /// Exit 1: needs attention (orange).
  case attention
  /// Exit 2 (the tool cannot judge, or is not installed, as its summary says), or no
  /// usable answer at all: gray.
  case unknown
  /// Not asked yet: gray too, but not a problem, so it never lights the menu-bar dot.
  case pending

  /// The kit's light this row's dot draws as: the same light, but `pending`, which the kit
  /// has no light for, draws as the kit's gray `unknown` dot. The row's own detail still
  /// says it is checking.
  public var kitLight: MenubarKitCore.Light {
    switch self {
    case .good: .good
    case .attention: .attention
    case .unknown, .pending: .unknown
    }
  }
}

/// The words the health rows use.
public enum HealthText {
  /// A row whose command has not answered yet.
  public static let checking = "checking"
  /// A row whose command gave no usable answer.
  public static let cannotJudge = "cannot judge"
}

/// One tool's row: its dot, its one-line detail, and the answer behind them.
public struct HealthRow: Equatable, Sendable {
  /// The tool the row is for.
  public let tool: Tool
  /// The row's dot.
  public let light: Light
  /// The one line beside the name: the answer's summary, or why there is none.
  public let detail: String
  /// The tool's answer, when it gave a usable one.
  public let report: HealthReport?
  /// Why the answer could not be used, when it could not.
  public let problem: String?

  /// Whether the row lights the menu-bar dot: an answer with a non-zero exit, or no usable
  /// answer. A row not yet asked does not.
  public var lightsDot: Bool { light == .attention || light == .unknown }
}

/// Turns a status command's outcome into a row.
public enum HealthJudge {
  /// The row for `tool` before its first answer.
  public static func checking(_ tool: Tool) -> HealthRow {
    HealthRow(tool: tool, light: .pending, detail: HealthText.checking, report: nil, problem: nil)
  }

  /// The row for `tool` from `outcome`: green on exit 0, orange on 1, gray on 2 with the
  /// answer's summary as its reason, and gray "cannot judge" for a timeout, a failure to
  /// start, an undecodable answer, or an answer that disagrees with the tool or exit code
  /// it came from. The verdict is never read: a tool that is not installed says so only
  /// in its summary, at exit 2.
  public static func row(for tool: Tool, outcome: CommandOutcome) -> HealthRow {
    switch outcome {
    case .timedOut:
      return cannotJudge(tool, "the status command timed out")
    case .couldNotStart(let reason):
      return cannotJudge(tool, "the status command could not start: \(reason)")
    case .exited(let code, let output, _):
      return answered(tool, code: Int(code), output: output)
    }
  }

  /// The row for `tool` from an exit with `code` and `output`.
  private static func answered(_ tool: Tool, code: Int, output: Data) -> HealthRow {
    guard let report = try? HealthReport.decode(output) else {
      return cannotJudge(tool, "the answer was not status JSON (exit \(code))")
    }
    guard report.tool == tool.rawValue else {
      return cannotJudge(tool, "the answer was for \(report.tool), not \(tool.rawValue)")
    }
    guard report.exitCode == code else {
      return cannotJudge(
        tool, "the answer says exit \(report.exitCode) but the command exited \(code)")
    }
    return HealthRow(
      tool: tool, light: lights[code], detail: report.summary, report: report, problem: nil)
  }

  /// Each exit code's dot, indexed by the code, which `HealthReport.decode` has already
  /// held to 0, 1, or 2.
  private static let lights: [Light] = [.good, .attention, .unknown]

  /// A gray row for `tool`, saying why in `problem`.
  private static func cannotJudge(_ tool: Tool, _ problem: String) -> HealthRow {
    HealthRow(
      tool: tool, light: .unknown, detail: HealthText.cannotJudge, report: nil, problem: problem)
  }
}

/// One tool's section of the full-status window: everything its answer said.
public struct StatusSection: Equatable, Sendable {
  /// The tool's display name.
  public let title: String
  /// The section's dot.
  public let light: Light
  /// The verdict, or the row's detail when there is no answer.
  public let verdict: String
  /// The answer's rows, in order.
  public let rows: [StatusRow]
  /// The answer's reasons' texts, in order.
  public let reasons: [String]
  /// Why there is no usable answer, when there is none.
  public let problem: String?

  /// The section for `row`.
  public init(row: HealthRow) {
    title = row.tool.displayName
    light = row.light
    verdict = row.report?.verdict ?? row.detail
    rows = row.report?.rows ?? []
    reasons = row.report?.reasons.map(\.text) ?? []
    problem = row.problem
  }

  /// One bulleted line per reason, in order, holding the reason's text exactly as the tool
  /// gave it. A String, so the window draws it verbatim: a reason comes from a tool's
  /// `status --json` answer, and a string literal around it would be read as Markdown.
  public var reasonLines: [String] {
    reasons.map { "• " + $0 }
  }
}

/// The rows, one per tool the settings can ask, in the menu's order.
public struct HealthBoard: Equatable, Sendable {
  /// One row per tool the board holds, in the order it was given them.
  public private(set) var rows: [HealthRow]

  /// A board of `tools`, each still checking; every tool by default.
  public init(tools: [Tool] = Tool.allCases) {
    rows = tools.map(HealthJudge.checking)
  }

  /// The row for `tool`; a tool the board does not hold reads as not yet asked, which
  /// never lights the dot.
  public func row(for tool: Tool) -> HealthRow {
    rows.first { $0.tool == tool } ?? HealthJudge.checking(tool)
  }

  /// Put `row` in its tool's place; a row for a tool the board does not hold is dropped.
  public mutating func record(_ row: HealthRow) {
    guard let index = rows.firstIndex(where: { $0.tool == row.tool }) else { return }
    rows[index] = row
  }

  /// Whether the menu-bar glyph shows its orange dot: any row answered with a non-zero
  /// exit, or with no usable answer. A row not yet asked does not count.
  public var needsAttention: Bool {
    rows.contains(where: \.lightsDot)
  }

  /// The status row label under which the relay lists its page's addresses.
  public static let pageRowLabel = "page"

  /// The relay's page addresses from its last status answer, in order; none before it
  /// answers or when the answer lists none.
  public var relayPageAddresses: [String] {
    (row(for: .relay).report?.rows ?? []).filter { $0.label == Self.pageRowLabel }.map(\.value)
  }

  /// The relay's first page address a tablet reaches, the first not on loopback; nil
  /// before it answers, when it lists none, or when it lists loopback ones only (a relay
  /// bound to this Mac).
  public var relayPageAddress: String? {
    relayPageAddresses.first { !TabletAddress.isLoopback($0) }
  }

  /// The full-status window's sections, one per row, in order.
  public var sections: [StatusSection] {
    rows.map(StatusSection.init(row:))
  }
}
