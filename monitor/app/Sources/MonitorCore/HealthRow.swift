import struct MenubarKitCore.Acknowledgments
import struct MenubarKitCore.Problem

/// One thing wrong with a tool, as its row says it.
struct HealthFailure: Equatable, Sendable {
  /// What the row says of it.
  let text: String
  /// What an acknowledgment remembers of it: one for each thing the text speaks for.
  let problems: [Problem]

  /// Whether all of it is acknowledged; one part that is not makes it a new failure.
  func isSeen(_ acknowledgments: Acknowledgments) -> Bool {
    problems.allSatisfy(acknowledgments.suppresses)
  }
}

/// One tool's row: its dot, what is wrong, and the answer behind them.
public struct HealthRow: Equatable, Sendable {
  /// The tool the row is for.
  public let tool: Tool
  /// The row's dot.
  public let light: Light
  /// What the row says when nothing is wrong with its tool: the answer's summary, or that
  /// there is no answer yet.
  let summary: String?
  /// The tool's answer, when it gave a usable one.
  public let report: HealthReport?
  /// Why the answer could not be used, or that it is overdue, when either is so.
  public let problem: String?
  /// That the tool is slow, when it is and its row is not yet overdue: no problem, so it is
  /// drawn plainly.
  public var note: String?
  /// When the answer behind the row came, worded, when the tool has been slow since; the
  /// row's own detail already says it.
  public var asOf: String?
  /// Every failure the last answer gave, in its order.
  var failures: [HealthFailure] = []
  /// That the tool has not answered for an hour, when it is so.
  var silence: HealthFailure?
  /// How much of the tool the row's own, current answer looked at.
  var reading = HealthReading.none

  /// What is wrong, for an acknowledgment: one or more per failure, none when nothing is.
  public var problems: [Problem] {
    failures.flatMap(\.problems) + (silence?.problems ?? [])
  }

  /// The one line beside the name, with nothing acknowledged.
  public var detail: String { detail(given: Acknowledgments()) }

  /// The one line beside the name: the first failure not in `acknowledgments`, and how many
  /// more there are, so a new one is never hidden behind one already seen. A row with all of
  /// them seen tells them all again, as its Undo brings them all back.
  func detail(given acknowledgments: Acknowledgments) -> String {
    let told =
      isQuiet(acknowledgments)
      ? failures : failures.filter { !$0.isSeen(acknowledgments) }
    let words = [told.first?.text ?? summary, silence?.text].compactMap(\.self)
    let more = told.count > 1 ? [HealthText.more(told.count - 1)] : []
    let line = (words.prefix(1) + more + words.dropFirst()).joined(separator: ", ")
    return asOf.map { HealthText.held(line, time: $0) } ?? line
  }

  /// Whether everything wrong with the row is acknowledged.
  func isQuiet(_ acknowledgments: Acknowledgments) -> Bool {
    !problems.isEmpty && problems.allSatisfy(acknowledgments.suppresses)
  }

  /// What hovering over the row says: why the answer could not be used or is overdue, or
  /// every failure when there are several, and that the tool is slow. Nil leaves the row's
  /// own detail.
  public var help: String? {
    let said = problem ?? (failures.count > 1 ? everyFailure : nil)
    return note.map { "\(said ?? detail); \($0)" } ?? said
  }

  /// Every failure's text, one to a line.
  var everyFailure: String { failures.map(\.text).joined(separator: "\n") }
}

/// What a health row's button does, if it has one.
public enum RowControl: Equatable, Sendable {
  /// No button: nothing is wrong.
  case none
  /// Acknowledge what is wrong.
  case acknowledge
  /// Undo that: everything wrong is acknowledged, and the row is drawn quiet.
  case undo
}

/// A health row as the menu draws it, given what the user has acknowledged.
public struct HealthLine: Equatable, Sendable {
  /// The tool the line is for.
  public let tool: Tool
  /// Its dot.
  public let light: Light
  /// What it says beside the name.
  public let detail: String
  /// What hovering over it says beyond that, if anything.
  public let help: String?
  /// What its button does.
  public let control: RowControl
  /// Whether its problems were acknowledged, so it is drawn quiet, in place.
  public var isQuiet: Bool { control == .undo }
  /// What is wrong, as the line was drawn: a click acknowledges this and nothing newer.
  let problems: [Problem]

  /// The line for `row`.
  init(_ row: HealthRow, given acknowledgments: Acknowledgments) {
    tool = row.tool
    light = row.light
    detail = row.detail(given: acknowledgments)
    help = row.help
    problems = row.problems
    control =
      if problems.isEmpty { .none } else if row.isQuiet(acknowledgments) { .undo } else {
        .acknowledge
      }
  }
}
