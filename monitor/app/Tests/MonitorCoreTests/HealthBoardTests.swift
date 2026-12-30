import Foundation
import Testing

import struct MenubarKitCore.Acknowledgments
import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome

@testable import MonitorCore

/// The row `tool`'s `outcome` answers with; a slow one, which these tests never give, fails.
private func judged(_ tool: Tool, _ outcome: CommandOutcome) throws -> HealthRow {
  try #require(HealthJudge.answer(for: tool, outcome: outcome))
}

@Test func theSevenToolsComeInTheMenusOrder() {
  #expect(
    Tool.allCases.map(\.displayName) == [
      "Scrobbler", "Apple Music", "Spotify", "Podcasts", "Relay", "Store", "Linernotes",
    ])
}

@Test func eachToolRunsItsOwnStatusCommand() {
  let settings = Sample.settings
  let timeout = StatusCommands.timeoutSeconds
  #expect(
    settings.statusCommand(for: .scrobbler)
      == Command(
        executable: "/opt/sample/bin/python3",
        arguments: ["/opt/sample/scrobbler.py", "status", "--json"], timeoutSeconds: timeout))
  for tool in [Tool.relay, .store, .linernotes] {
    #expect(
      settings.statusCommand(for: tool)
        == Command(
          executable: "/opt/sample/bin/python3",
          arguments: ["/opt/sample/listensmith.py", tool.rawValue, "status", "--json"],
          timeoutSeconds: timeout))
  }
}

@Test func settingsWithoutAScrobblerHaveNoScrobblerCommand() {
  let settings = Sample.settingsWithoutScrobbler
  #expect(settings.statusCommand(for: .scrobbler) == nil)
  #expect(settings.statusCommands.map(\.tool) == [.relay, .store, .linernotes])
  #expect(
    settings.statusCommands.map(\.command)
      == [Tool.relay, .store, .linernotes].map {
        settings.statusCommand(for: $0)
      })
}

@Test func settingsWithAScrobblerAskEveryTool() {
  #expect(
    Sample.settings.statusCommands.map(\.tool) == [.scrobbler, .relay, .store, .linernotes])
  #expect(
    Sample.settings.statusCommands(
      appleMusicInstalled: true, spotifyInstalled: true, podcastsInstalled: true
    ).map(\.tool)
      == Tool.allCases)
}

@Test func aBoardOfSomeToolsHoldsOnlyTheirRows() throws {
  var board = HealthBoard(tools: [.relay, .store, .linernotes])
  #expect(board.rows.map(\.tool) == [.relay, .store, .linernotes])
  #expect(board.sections.map(\.title) == ["Relay", "Store", "Linernotes"])
  // A tool the board does not hold reads as not yet asked, and recording it changes
  // nothing, so it can never light the dot.
  #expect(board.row(for: .scrobbler).light == .pending)
  board.record(try judged(.scrobbler, .couldNotStart("gone")))
  #expect(board.rows.map(\.tool) == [.relay, .store, .linernotes])
  #expect(!board.needsAttention(Acknowledgments()))
}

@Test func aHealthyAnswerIsGreenWithItsSummary() throws {
  let row = try judged(
    .store, .exited(code: 0, output: Sample.status("store", exit: 0), errorTail: ""))
  #expect(row.light == .good)
  #expect(row.detail == "healthy")
  #expect(row.report?.tool == "store")
  #expect(row.problem == nil)
}

@Test func anExitOfOneIsOrangeWithItsSummary() throws {
  let output = Sample.status("linernotes", exit: 1, summary: "3 failures to retry")
  let row = try judged(.linernotes, .exited(code: 1, output: output, errorTail: ""))
  #expect(row.light == .attention)
  #expect(row.detail == "3 failures to retry")
}

@Test func anExitOfTwoIsGrayWithItsSummaryAsTheReason() throws {
  // A tool that is not installed answers exit 2, verdict "cannot judge", and says so in
  // its summary; the row is gray, keeps the answer, and lights the dot.
  let output = Sample.status("store", exit: 2, summary: "not installed: no launch agent")
  let row = try judged(.store, .exited(code: 2, output: output, errorTail: ""))
  #expect(row.light == .unknown)
  #expect(row.detail == "not installed: no launch agent")
  #expect(row.report?.exitCode == 2)
  #expect(row.problem == nil)
  var board = HealthBoard()
  board.record(row)
  #expect(board.needsAttention(Acknowledgments()))
}

@Test func aCommandThatCouldNotStartCannotJudge() throws {
  let row = try judged(.relay, .couldNotStart("no such file"))
  #expect(row.light == .unknown)
  #expect(row.problem == "the status command could not start: no such file")
}

@Test func anUndecodableAnswerCannotJudge() throws {
  let row = try judged(.store, .exited(code: 1, output: Data("oops".utf8), errorTail: ""))
  #expect(row.light == .unknown)
  #expect(row.detail == HealthText.cannotJudge)
  #expect(row.problem == "the answer was not status JSON (exit 1)")
}

@Test func anAnswerForAnotherToolCannotJudge() throws {
  let row = try judged(
    .store, .exited(code: 0, output: Sample.status("relay", exit: 0), errorTail: ""))
  #expect(row.light == .unknown)
  #expect(row.problem == "the answer was for relay, not store")
}

@Test func anAnswerDisagreeingWithItsExitCannotJudge() throws {
  let row = try judged(
    .store, .exited(code: 0, output: Sample.status("store", exit: 1), errorTail: ""))
  #expect(row.light == .unknown)
  #expect(row.problem == "the answer says exit 1 but the command exited 0")
}

@Test func aNewBoardIsCheckingEveryTool() {
  let board = HealthBoard()
  #expect(board.rows.map(\.tool) == Tool.allCases)
  #expect(board.rows.allSatisfy { $0.light == .pending && $0.detail == HealthText.checking })
  // Not yet asked is not a problem: the dot stays off until an answer says otherwise.
  #expect(!board.needsAttention(Acknowledgments()))
}

@Test func theDotShowsWhenAnyRowNeedsAttention() throws {
  var board = HealthBoard()
  for tool in Tool.allCases {
    let output = Sample.status(tool.rawValue, exit: 0)
    board.record(
      try judged(tool, .exited(code: 0, output: output, errorTail: "")))
  }
  #expect(!board.needsAttention(Acknowledgments()))
  let output = Sample.status("linernotes", exit: 1, summary: "3 failures to retry")
  board.record(
    try judged(.linernotes, .exited(code: 1, output: output, errorTail: "")))
  #expect(board.needsAttention(Acknowledgments()))
  #expect(board.rows.map(\.light) == [.good, .good, .good, .good, .good, .good, .attention])
}

@Test func aRowThatCannotJudgeLightsTheDot() throws {
  var board = HealthBoard()
  board.record(try judged(.relay, .couldNotStart("gone")))
  #expect(board.needsAttention(Acknowledgments()))
  #expect(board.row(for: .relay).problem == "the status command could not start: gone")
}

@Test func eachSectionOfTheFullStatusCarriesItsAnswer() throws {
  var board = HealthBoard()
  let output = Sample.status("store", exit: 1, summary: "queue has 3 waiting")
  board.record(
    try judged(.store, .exited(code: 1, output: output, errorTail: "")))
  board.record(try judged(.relay, .couldNotStart("gone")))
  let sections = board.sections
  #expect(
    sections.map(\.title) == [
      "Scrobbler", "Apple Music", "Spotify", "Podcasts", "Relay", "Store", "Linernotes",
    ])
  let store = sections[5]
  #expect(store.verdict == "needs attention")
  #expect(store.light == .attention)
  #expect(store.rows == [StatusRow(label: "listens", value: "1200")])
  #expect(store.reasons == ["queue has 3 waiting"])
  #expect(store.problem == nil)
  let relay = sections[4]
  #expect(relay.verdict == HealthText.cannotJudge)
  #expect(relay.rows.isEmpty)
  #expect(relay.reasons.isEmpty)
  #expect(relay.problem == "the status command could not start: gone")
  #expect(sections[0].verdict == HealthText.checking)
}

// A reason comes from a tool's `status --json` answer, the scrobbler's from an external
// script, so its line must reach the window as the plain text it was: a String the window
// draws verbatim, never a string literal SwiftUI would read as Markdown.
@Test func aReasonLineKeepsItsTextAsGivenMarkdownAndAll() throws {
  var board = HealthBoard()
  let reason = "see [the log](https://example.invalid/x) **now**"
  let output = Sample.status("store", exit: 1, summary: reason)
  board.record(
    try judged(.store, .exited(code: 1, output: output, errorTail: "")))
  #expect(board.sections[5].reasonLines == ["• " + reason])
  #expect(board.sections[4].reasonLines.isEmpty)
}
