import Foundation
import Testing

import struct MenubarKitCore.Acknowledgments
import enum MenubarKitCore.CommandOutcome
import let MenubarKitCore.defaultPatienceSeconds

@testable import MonitorCore

// Two promises for each kind of failure: a new one is never hidden by an old acknowledgment,
// and the same one never comes back by itself. The reasons are the tools' own words.

/// What becomes of `second` after `first` was acknowledged: whether it stays quiet.
@MainActor
private func staysQuiet(_ first: [Said], then second: [Said], from tool: Tool = .store) -> Bool {
  let rig = AcknowledgeRig()
  rig.give(answer(tool, 1, first), to: tool)
  #expect(rig.dot)
  rig.acknowledge(tool)
  #expect(!rig.dot)
  #expect(rig.isQuiet(tool))
  rig.next(answer(tool, 1, second), to: tool)
  #expect(rig.isQuiet(tool) == !rig.dot)
  return !rig.dot
}

@MainActor
@Test func anAgeThatGrowsIsTheSameFailure() {
  func export(_ hours: Int) -> [Said] {
    [Said(text: "the last successful export is \(hours) hours old")]
  }
  #expect(staysQuiet(export(30), then: export(31)))
  func beat(_ seconds: Int) -> [Said] {
    [Said(text: "the app's heartbeat is \(seconds) s old")]
  }
  #expect(staysQuiet(beat(95), then: beat(155), from: .relay))
}

@MainActor
@Test func aSecondStaleSpellIsANewFailure() {
  // No answer came between the two, as when the Mac slept through the good export.
  func export(_ hours: Int, since epoch: Int) -> [Said] {
    let text = "the last successful export is \(hours) hours old"
    return [Said(text: text, cause: "no export since \(epoch)")]
  }
  #expect(staysQuiet(export(49, since: 100), then: export(50, since: 100)))
  #expect(!staysQuiet(export(49, since: 100), then: export(49, since: 200)))
}

@MainActor
@Test func aNewConflictIsANewFailure() {
  func conflicts(_ text: String) -> [Said] { [Said(text: text)] }
  let one = conflicts("1 conflict waits to be settled")
  #expect(staysQuiet(one, then: one))
  #expect(!staysQuiet(one, then: conflicts("2 conflicts wait to be settled")))
}

@MainActor
@Test func aCauseFromTheToolOutranksItsText() {
  func pass(_ time: String, after: String) -> [Said] {
    let text = "the last watch pass failed (StoreError) at \(time); the watch log has the detail"
    return [Said(text: text, cause: "watch passes failed (StoreError) after \(after)")]
  }
  let first = pass("2026-12-20T09:00:00-05:00", after: "100")
  let later = pass("2026-12-20T09:01:00-05:00", after: "100")
  #expect(staysQuiet(first, then: later, from: .linernotes))
  #expect(
    !staysQuiet(first, then: pass("2026-12-20T09:01:00-05:00", after: "200"), from: .linernotes))
}

@MainActor
@Test func eachReasonIsAProblemOfItsOwn() {
  let agent = Said(text: "the server agent is missing, not loaded")
  let conflict = Said(text: "1 conflict waits to be settled")
  // One of two ends: the other was seen already. A new one beside it was not.
  #expect(staysQuiet([agent, conflict], then: [conflict]))
  #expect(!staysQuiet([conflict], then: [agent, conflict]))
  // Two reasons with one cause are one problem.
  let lookups = [Said(text: "a", cause: "c"), Said(text: "b", cause: "c")]
  #expect(staysQuiet(lookups, then: [Said(text: "a", cause: "c")]))
}

@MainActor
@Test func aSlowCheckBesideAFailureChangesNothing() {
  let conflict = Said(text: "1 conflict waits to be settled")
  let late = Said(
    text: "the database was not read: another process held its lock", kind: "cannot judge",
    late: true)
  let agent = Said(text: "the server agent is missing, not loaded")
  let rig = AcknowledgeRig()
  rig.give(answer(.store, 1, [agent, conflict]))
  rig.acknowledge()
  // The conflict was not looked for, so it has not recovered.
  rig.next(answer(.store, 1, [agent, late]))
  #expect(!rig.dot)
  rig.next(answer(.store, 1, [agent, conflict]))
  #expect(!rig.dot)
  // Slow alone, by the tool's word or the app's limit, keeps the last answer and its quiet.
  rig.next(answer(.store, 75, [late]))
  #expect(rig.isQuiet())
  rig.next(.timedOut)
  #expect(rig.isQuiet())
}

@MainActor
@Test func aRecoveryEndsTheAcknowledgment() {
  let failed = answer(.store, 1, [Said(text: "the server does not answer on 127.0.0.1:1")])
  let rig = AcknowledgeRig()
  rig.give(failed)
  rig.acknowledge()
  rig.next(answer(.store, 0, []))
  #expect(rig.store.kept.isEmpty)
  rig.next(failed)
  #expect(rig.dot)
}

@MainActor
@Test func anAnswerThatCannotJudgeIsAFailureOfItsOwnAndRecoversNothing() {
  let rig = AcknowledgeRig()
  rig.give(answer(.store, 1, [Said(text: "1 conflict waits to be settled")]))
  rig.acknowledge()
  rig.next(answer(.store, 2, [Said(text: "the config cannot be read: x", kind: "cannot judge")]))
  #expect(rig.dot)
  rig.acknowledge()
  rig.next(.couldNotStart("no such file"))
  #expect(rig.dot)
  rig.acknowledge()
  rig.next(.couldNotStart("no such file"))
  #expect(!rig.dot)
  rig.next(answer(.store, 1, [Said(text: "1 conflict waits to be settled")]))
  #expect(!rig.dot)
  // An exit that gives no reason is named by its summary.
  rig.next(answer(.store, 1, []))
  #expect(rig.dot)
  rig.acknowledge()
  #expect(!rig.dot)
}

@MainActor
@Test func aToolOverdueIsOneFailureUntilItAnswers() {
  let rig = AcknowledgeRig()
  rig.give(answer(.store, 1, [Said(text: "1 conflict waits to be settled")]))
  rig.acknowledge()
  func slow(after seconds: Double) {
    rig.clock.advance(by: seconds)
    rig.runner.answer(containing: "store status", with: .timedOut)
  }
  slow(after: 60)
  #expect(!rig.dot)
  slow(after: defaultPatienceSeconds + 60)
  #expect(rig.dot)
  rig.acknowledge()
  slow(after: defaultPatienceSeconds + 60)
  #expect(!rig.dot)
  // Any answer ends it, even one that cannot judge; the next silence is a new failure.
  rig.next(answer(.store, 2, [Said(text: "x", kind: "cannot judge")]))
  rig.acknowledge()
  slow(after: 60)
  #expect(!rig.dot)
  slow(after: defaultPatienceSeconds + 60)
  #expect(rig.dot)
}

@MainActor
@Test func undoBringsARowBackAndTheStoreOutlivesTheApp() {
  let failed = answer(.store, 1, [Said(text: "1 conflict waits to be settled")])
  let first = AcknowledgeRig()
  first.give(failed)
  var redraws = 0
  first.controller.onChange = { redraws += 1 }
  first.acknowledge()
  #expect(redraws == 1)

  let next = AcknowledgeRig(store: first.store.kept)
  #expect(!next.dot)
  next.give(failed)
  #expect(next.isQuiet())
  redraws = 0
  next.controller.onChange = { redraws += 1 }
  next.controller.undoAcknowledge(next.line())
  #expect(redraws == 1)
  #expect(next.dot)
  #expect(next.store.kept.isEmpty)
}

@MainActor
@Test func aRowWithNothingWrongIsNeverQuiet() {
  let rig = AcknowledgeRig()
  #expect(rig.ready.health.allSatisfy { $0.control == .none })
  #expect(rig.ready.health.allSatisfy { $0.problems.isEmpty })
  #expect(!rig.dot)
}
