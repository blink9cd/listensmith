import struct MenubarKitCore.Acknowledgments
import enum MenubarKitCore.Cause
import enum MenubarKitCore.Light
import struct MenubarKitCore.Problem
import struct MenubarKitCore.ProblemSplit

/// How much of its tool a row's answer looked at, which is what it can say has recovered.
public enum HealthReading: Equatable, Sendable {
  /// No answer now: nothing has recovered.
  case none
  /// An answer that left something out: only the tool's silence is over.
  case partial
  /// Every check ran: a failure the answer does not name has recovered.
  case whole
}

/// What an acknowledgment remembers of a health row: one problem per failure its tool names,
/// so that one ending, or a new one beside it, leaves the others as they were. A reason that
/// speaks for several, as a count of failed lookups does, has one for each.
enum HealthProblems {
  /// The failure of a tool that has not answered for an hour, whatever the hour.
  private static let silence = "no answer"

  /// The failures in `report`, answered with an exit the row lights for `light`. A check that
  /// was only slow is none; an answer that names no failure is named by its summary. Two
  /// reasons with one cause have one problem, which either keeps or ends.
  static func of(_ report: HealthReport, tool: Tool, light: MonitorCore.Light)
    -> [HealthFailure]
  {
    guard light != .good else { return [] }
    let named = report.reasons.filter { !$0.isLate }.map { reason in
      failure(
        tool, reason.text, causes: causes(of: reason),
        light: reason.kind == StatusReason.needsAttention ? .attention : .unknown)
    }
    return named.isEmpty
      ? [
        failure(tool, report.summary, causes: [Cause.steady(report.summary)], light: light.kitLight)
      ] : named
  }

  /// The failure of an answer that could not be used, for `reason`.
  static func unusable(_ tool: Tool, _ reason: String) -> HealthFailure {
    failure(tool, HealthText.cannotJudge, causes: [Cause.steady(reason)], light: .unknown)
  }

  /// What names the failures behind `reason`: its list, its one cause, or its text without
  /// its ages.
  private static func causes(of reason: StatusReason) -> [String] {
    if let causes = reason.causes, !causes.isEmpty { return causes }
    return [reason.cause ?? Cause.steady(reason.text)]
  }

  /// What `text` says is wrong, named by `causes`.
  private static func failure(
    _ tool: Tool, _ text: String, causes: [String], light: MenubarKitCore.Light
  ) -> HealthFailure {
    HealthFailure(text: text, problems: causes.map { problem(tool, cause: $0, light: light) })
  }

  /// The problem of a tool that is overdue.
  static func overdue(_ tool: Tool) -> Problem {
    problem(tool, cause: silence, light: .attention)
  }

  /// The ids in `kept` that `row` says have recovered: every one it does not name, except
  /// those its answer says still stand.
  static func recovered(_ row: HealthRow, kept: [String]) -> Set<String> {
    switch row.reading {
    case .none: []
    case .partial: [overdue(row.tool).id]
    case .whole: Set(kept.filter { $0.hasPrefix(prefix(row.tool)) }).subtracting(standing(row))
    }
  }

  /// The ids of what `row`'s answer says still stands, though it needs nothing now.
  private static func standing(_ row: HealthRow) -> Set<String> {
    Set((row.report?.standing ?? []).map { prefix(row.tool) + $0 })
  }

  /// One failure of `tool`. Its cause is in its id, since a tool can have several at once.
  private static func problem(
    _ tool: Tool, cause: String, light: MenubarKitCore.Light
  ) -> Problem {
    Problem(id: prefix(tool) + cause, cause: cause, light: light)
  }

  /// What every id of `tool` starts with.
  private static func prefix(_ tool: Tool) -> String { "\(tool.rawValue): " }
}

extension HealthBoard {
  /// Whether the menu-bar glyph shows its orange dot: any failure not acknowledged. A row not
  /// yet asked, or only slow, has none.
  public func needsAttention(_ acknowledgments: Acknowledgments) -> Bool {
    ProblemSplit(rows.flatMap(\.problems), acknowledgments: acknowledgments).worst != nil
  }

  /// Drop the acknowledgments the board's answers end.
  func reconcile(_ acknowledgments: inout Acknowledgments) {
    let kept = Array(acknowledgments.stored.keys)
    let recovered = rows.flatMap { HealthProblems.recovered($0, kept: kept) }
    acknowledgments.reconcile(
      shown: rows.flatMap(\.problems), healthy: Set(recovered), readable: true, absent: .unknown)
  }
}
