import Foundation
import MenubarKitCore

/// A health row's dot.
public enum Light: Sendable {
  /// Exit 0: healthy (green).
  case good
  /// Exit 1, or no answer for an hour awake: needs attention (orange).
  case attention
  /// Exit 2 (the tool cannot judge, or is not installed, as its summary says), or no
  /// usable answer at all: gray.
  case unknown
  /// Not asked yet: no problem, so it never lights the menu-bar dot.
  case pending
  /// Slow, and never answered yet: the kit's gray dash. Nothing is known, so it never
  /// lights the menu-bar dot.
  case waiting

  /// The kit's light this row's dot draws as: the same light, but `pending`, which the kit
  /// has no light for, draws as the kit's gray dash. Its gray dot would make a row not yet
  /// asked a problem. The row's own detail still says it is checking.
  public var kitLight: MenubarKitCore.Light {
    switch self {
    case .good: .good
    case .attention: .attention
    case .unknown: .unknown
    case .pending, .waiting: .waiting
    }
  }
}

/// The words the health rows use.
public enum HealthText {
  /// A row whose command has not answered yet.
  public static let checking = "checking"
  /// A row whose command gave no usable answer.
  public static let cannotJudge = "cannot judge"
  /// A row whose command is slow and has never answered.
  public static let waiting = "waiting to answer"
  /// Why a waiting row has nothing to show.
  public static let waitingNote = "slow to answer, and it has not answered yet"
  /// Why a held row shows an old answer.
  public static let heldNote = "slow to answer, so this is its last answer"

  /// How many failures a row has beyond the one it tells.
  static func more(_ count: Int) -> String { "and \(count) more" }

  /// A held row's `detail` or verdict, with the time its answer came.
  static func held(_ detail: String, time: String) -> String { "\(detail), as of \(time)" }

  /// That a tool is overdue, in whole hours awake without an answer.
  static func overdue(ageSeconds: Double) -> String {
    "no answer for \(Int(ageSeconds / secondsPerHour)) h"
  }

  /// When an overdue tool last answered, or that it never did.
  static func lastAnswer(time: String?) -> String {
    time.map { "it last answered at \($0)" } ?? "it has not answered since the app started"
  }

  private static let secondsPerHour: Double = 3600
}

/// One answer a status command gave, as the row it makes, and when it came.
struct HealthAnswer: Equatable, Sendable {
  /// The row the answer makes while it is current.
  let row: HealthRow
  /// When it came, by the wall clock, since the kit's ages count only time awake.
  let date: Date
}

/// Turns a status command's outcome into a row.
public enum HealthJudge {
  /// The row for `tool` before its first answer.
  public static func checking(_ tool: Tool) -> HealthRow {
    HealthRow(tool: tool, light: .pending, summary: HealthText.checking, report: nil, problem: nil)
  }

  /// The row to show for `tool` at `standing`: a current answer's own, a slow one's last
  /// answer with its light kept, a quiet wait before any, and orange once overdue. `time`
  /// words when an answer came.
  static func row(
    for tool: Tool, standing: Standing<HealthAnswer>, time: (Date) -> String
  ) -> HealthRow {
    switch standing {
    case .current(let answer):
      return answer.row
    case .held(let answer, _):
      let last = answer.row
      return HealthRow(
        tool: tool, light: last.light, summary: last.summary, report: last.report,
        problem: last.problem, note: HealthText.heldNote, asOf: time(answer.date),
        failures: last.failures)
    case .waiting:
      return HealthRow(
        tool: tool, light: .waiting, summary: HealthText.waiting, report: nil, problem: nil,
        note: HealthText.waitingNote)
    case .overdue(let answer, let ageSeconds):
      return overdueRow(
        for: tool, overdue: HealthText.overdue(ageSeconds: ageSeconds), last: answer?.row,
        lastAnswer: HealthText.lastAnswer(time: answer.map { time($0.date) }))
    }
  }

  /// The orange row for a tool that is `overdue`. A bad `last` answer keeps its words, since
  /// slowness is no evidence that it was fixed; they lead the detail, whose end the menu cuts.
  private static func overdueRow(
    for tool: Tool, overdue: String, last: HealthRow?, lastAnswer: String
  ) -> HealthRow {
    let failures = last?.failures ?? []
    var problem = "\(overdue); \(lastAnswer)"
    if let last, !failures.isEmpty { problem += ": \(last.problem ?? last.everyFailure)" }
    return HealthRow(
      tool: tool, light: .attention, summary: nil, report: last?.report, problem: problem,
      failures: failures,
      silence: HealthFailure(text: overdue, problems: [HealthProblems.overdue(tool)]))
  }

  /// The row `tool`'s `outcome` answers with, or nil when it only ran out of time, which
  /// says nothing about the tool: green on exit 0, orange on 1, gray on 2 with the
  /// answer's summary as its reason, and gray "cannot judge" for a failure to
  /// start, an undecodable answer, or an answer that disagrees with the tool or exit code
  /// it came from. The verdict is never read: a tool that is not installed says so only
  /// in its summary, at exit 2.
  public static func answer(for tool: Tool, outcome: CommandOutcome) -> HealthRow? {
    switch outcome {
    case .timedOut:
      return nil
    case .couldNotStart(let reason):
      return cannotJudge(tool, "the status command could not start: \(reason)")
    case .exited(let code, let output, _):
      return answered(tool, code: Int(code), output: output)
    }
  }

  /// The row for `tool` from an exit with `code` and `output`; nil for its own answer that
  /// it only ran out of time.
  private static func answered(_ tool: Tool, code: Int, output: Data) -> HealthRow? {
    if tool == .spotify, let adapted = SpotifyStatusAdapter.decode(output, exitCode: code),
      let light = lights[adapted.exitCode]
    {
      return row(from: adapted, tool: tool, light: light)
    }
    if tool == .podcasts, let adapted = PodcastsStatusAdapter.decode(output, exitCode: code),
      let light = lights[adapted.exitCode]
    {
      return row(from: adapted, tool: tool, light: light)
    }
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
    guard let light = lights[code] else { return nil }
    return row(from: report, tool: tool, light: light)
  }

  /// Build one `HealthRow` from a validated `HealthReport` and its judged `light`.
  private static func row(from report: HealthReport, tool: Tool, light: Light) -> HealthRow {
    let whole = report.exitCode != cannotJudgeCode && report.reasons.allSatisfy(\.checkedAll)
    return HealthRow(
      tool: tool, light: light, summary: report.summary, report: report, problem: nil,
      failures: HealthProblems.of(report, tool: tool, light: light),
      reading: whole ? .whole : .partial)
  }

  /// Each judging exit code's dot. `HealthReport.decode` has already refused every other
  /// code but `timedOutExitCode`, which judges nothing.
  private static let lights: [Int: Light] = [0: .good, 1: .attention, cannotJudgeCode: .unknown]
  /// The exit code of a tool that could not look at everything.
  private static let cannotJudgeCode = 2

  /// A gray row for `tool`, saying why in `problem`.
  private static func cannotJudge(_ tool: Tool, _ problem: String) -> HealthRow {
    HealthRow(
      tool: tool, light: .unknown, summary: nil, report: nil, problem: problem,
      failures: [HealthProblems.unusable(tool, problem)], reading: .partial)
  }
}

/// Actionable remediation control shown below a status section's reasons.
public enum SectionRemediation: Equatable, Sendable {
  /// Show buttons to open Full Disk Access settings and reveal `Listensmith Podcasts.app`.
  case podcastsFullDiskAccess
}

/// One tool's section of the full-status window: everything its answer said.
public struct StatusSection: Equatable, Sendable {
  /// The tool's display name.
  public let title: String
  /// The section's dot.
  public let light: Light
  /// The verdict, with when it was given if the tool has been slow since, or the row's
  /// detail when there is no answer or it is overdue.
  public let verdict: String
  /// The answer's rows, in order.
  public let rows: [StatusRow]
  /// The answer's reasons' texts, in order.
  public let reasons: [String]
  /// Why there is no usable answer, or that it is overdue, when either is so.
  public let problem: String?
  /// That the tool is slow, when it is: no problem, so the window draws it plainly.
  public let note: String?
  /// Optional self-service remediation control to render below `reasonLines`.
  public let remediation: SectionRemediation?

  /// The section for `row`.
  public init(row: HealthRow) {
    title = row.tool.displayName
    light = row.light
    // A row with a problem speaks for itself: an overdue row's last verdict may say healthy.
    let answered = row.problem == nil ? row.report?.verdict : nil
    let dated = answered.map { verdict in
      row.asOf.map { HealthText.held(verdict, time: $0) } ?? verdict
    }
    verdict = dated ?? row.detail
    rows = row.report?.rows ?? []
    reasons = row.report?.reasons.map(\.text) ?? []
    problem = row.problem
    note = row.note
    if row.tool == .podcasts,
      let reportReasons = row.report?.reasons,
      reportReasons.contains(where: { $0.cause == PodcastsStatusAdapter.fullDiskAccessDeniedCause })
    {
      remediation = .podcastsFullDiskAccess
    } else {
      remediation = nil
    }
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

  /// Replace the watched tool list in `tools` order, keeping existing rows for retained tools.
  public mutating func setTools(_ tools: [Tool]) {
    let existing = Dictionary(uniqueKeysWithValues: rows.map { ($0.tool, $0) })
    rows = tools.map { existing[$0] ?? HealthJudge.checking($0) }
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
