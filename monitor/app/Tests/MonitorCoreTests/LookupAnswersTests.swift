import Foundation
import Testing

import enum MenubarKitCore.CommandOutcome

@testable import MonitorCore

// Failed lookups come due, settle, and fail again one by one, while their row stands for all of
// them. The answers in `Fixtures/linernotes-lookups.json` are linernotes' own: its suite
// `test_ln_status_lookups` fails when they are not what its status writes.

/// A controller given linernotes' answers by the name of their step.
@MainActor
private struct LookupRig {
  let rig = AcknowledgeRig()
  private let answers: [String: Any]

  init() throws {
    let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
      .deletingLastPathComponent().appendingPathComponent("Fixtures/linernotes-lookups.json")
    let json = try JSONSerialization.jsonObject(with: Data(contentsOf: url))
    answers = try #require(json as? [String: Any])
  }

  /// Ask again, and answer with the one of `step`; whether the dot then shows.
  func dot(after step: String) throws -> Bool {
    let answer = try #require(answers[step] as? [String: Any])
    let code = try #require(answer["exit_code"] as? Int)
    let output = try JSONSerialization.data(withJSONObject: answer)
    rig.next(.exited(code: Int32(code), output: output, errorTail: ""), to: .linernotes)
    return rig.dot
  }
}

@MainActor
@Test func lookupsOfOneRunComingDueInTurnStayQuiet() throws {
  let lookups = try LookupRig()
  #expect(try lookups.dot(after: "first due"))
  lookups.rig.acknowledge(.linernotes)
  #expect(try !lookups.dot(after: "second due"))
  #expect(try !lookups.dot(after: "newest settled"))
  #expect(lookups.rig.isQuiet(.linernotes))
}

@MainActor
@Test func aRetryThatFailsAlikeStaysQuietAndANewFailureShows() throws {
  let lookups = try LookupRig()
  #expect(try lookups.dot(after: "newest settled"))
  lookups.rig.acknowledge(.linernotes)
  // Between the retry and the next one there is no row, and still nothing has recovered.
  #expect(try !lookups.dot(after: "retried"))
  #expect(lookups.rig.line(.linernotes).control == .none)
  #expect(try !lookups.dot(after: "due again"))
  #expect(lookups.rig.isQuiet(.linernotes))
  #expect(try lookups.dot(after: "another fails"))
  #expect(lookups.rig.line(.linernotes).control == .acknowledge)
}

@MainActor
@Test func aLookupThatSucceededAndFailsAgainIsNew() throws {
  let lookups = try LookupRig()
  #expect(try lookups.dot(after: "another fails"))
  lookups.rig.acknowledge(.linernotes)
  #expect(try !lookups.dot(after: "one settled"))
  #expect(try lookups.dot(after: "it fails anew"))
  lookups.rig.acknowledge(.linernotes)
  #expect(try lookups.dot(after: "other reason"))
  // One click takes in the whole group, and one Undo brings it all back.
  lookups.rig.acknowledge(.linernotes)
  #expect(!lookups.rig.dot)
  lookups.rig.controller.undoAcknowledge(lookups.rig.line(.linernotes))
  #expect(lookups.rig.dot)
  #expect(lookups.rig.store.kept.isEmpty)
}

@MainActor
@Test func anAnswerWithoutTheListReadsByItsOneCause() {
  func quiet(_ first: Said, then second: Said) -> Bool {
    let rig = AcknowledgeRig()
    rig.give(answer(.linernotes, 1, [first]), to: .linernotes)
    rig.acknowledge(.linernotes)
    rig.next(answer(.linernotes, 1, [second]), to: .linernotes)
    return !rig.dot
  }
  let one = Said(text: "1 failed lookup is past its retry time", cause: "a", causes: nil)
  let two = Said(text: "2 failed lookups are past their retry time", cause: "a", causes: [])
  #expect(quiet(one, then: two))
  #expect(!quiet(one, then: Said(text: one.text, cause: "b")))
  // The list outranks the one cause, and a group is told as the one failure it is.
  #expect(!quiet(one, then: Said(text: one.text, cause: "a", causes: ["a", "b"])))
  let rig = AcknowledgeRig()
  rig.give(answer(.linernotes, 1, [Said(text: "x", causes: ["a", "b"])]), to: .linernotes)
  #expect(rig.line(.linernotes).detail == "x")
  #expect(rig.line(.linernotes).problems.count == 2)
}
