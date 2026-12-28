import Foundation
import Testing

import struct MenubarKitCore.Acknowledgments
import enum MenubarKitCore.CommandOutcome
import enum MenubarKitCore.Light
import let MenubarKitCore.defaultPatienceSeconds

@testable import MonitorCore

// What a health row says and offers once something in it is acknowledged: a failure never
// seen is always the one told, and nothing leaves the row unseen.

private let agent = Said(text: "the server agent is missing, not loaded")
private let export = Said(text: "no successful export is recorded")
private let conflict = Said(text: "1 conflict waits to be settled", cause: "conflicts up to 4.0")

@MainActor
@Test func aRowSaysHowManyFailuresItHasAndHoverGivesThemAll() {
  let rig = AcknowledgeRig()
  rig.give(answer(.store, 1, [agent]))
  #expect(rig.line().detail == agent.text)
  #expect(rig.line().help == nil)
  rig.next(answer(.store, 1, [agent, export, conflict]))
  #expect(rig.line().detail == "\(agent.text), and 2 more")
  #expect(rig.line().help == [agent, export, conflict].map(\.text).joined(separator: "\n"))
}

@MainActor
@Test func aNewFailureIsToldInItsOwnWordsNotTheOldOnes() {
  let rig = AcknowledgeRig()
  rig.give(answer(.store, 1, [agent, export]))
  rig.acknowledge()
  #expect(rig.line().detail == "\(agent.text), and 1 more")
  rig.next(answer(.store, 1, [agent, export, conflict]))
  #expect(rig.line().detail == conflict.text)
  #expect(rig.line().help?.contains(agent.text) == true)
  #expect(rig.line().control == .acknowledge)
}

@MainActor
@Test func aSlowRowTellsWhatIsNewAndWhenItWasSaid() {
  let rig = AcknowledgeRig()
  rig.give(answer(.store, 1, [agent]))
  rig.acknowledge()
  rig.next(answer(.store, 1, [agent, export, conflict]))
  rig.next(.timedOut)
  #expect(rig.line().detail.hasPrefix("\(export.text), and 1 more, as of "))
  #expect(rig.line().help?.contains(conflict.text) == true)
}

@MainActor
@Test func anOverdueRowKeepsEveryEarlierFailure() {
  let rig = AcknowledgeRig()
  rig.give(answer(.store, 1, [agent, conflict]))
  func slow() {
    rig.clock.advance(by: defaultPatienceSeconds + 60)
    rig.runner.answer(containing: "store status", with: .timedOut)
  }
  rig.clock.advance(by: 60)
  rig.runner.answer(containing: "store status", with: .timedOut)
  slow()
  #expect(rig.line().detail == "\(agent.text), and 1 more, no answer for 1 h")
  #expect(rig.line().help?.contains(conflict.text) == true)
  // One click takes in the failures from before the silence, so they do not come back.
  rig.acknowledge()
  #expect(!rig.dot)
  rig.next(answer(.store, 1, [agent, conflict]))
  #expect(!rig.dot)
  // Silent again, only the silence is new.
  rig.next(.timedOut)
  slow()
  #expect(rig.dot)
  #expect(rig.line().detail.hasPrefix("no answer for "))
}

@MainActor
@Test func aMomentsFaultBesideAnAcknowledgedOneNeverBlinksTheDot() {
  let rig = AcknowledgeRig()
  rig.give(answer(.store, 1, [export]))
  rig.acknowledge()
  let busy = Said(text: "the server on 127.0.0.1:1 is busy: every request slot is taken")
  rig.controller.refreshHealth()
  rig.runner.answer(containing: "store status", with: answer(.store, 1, [export, busy]))
  #expect(!rig.dot)
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "store status", with: answer(.store, 1, [export]))
  #expect(!rig.dot)
  #expect(rig.isQuiet())
  // One that is still there at the recheck shows.
  rig.next(answer(.store, 1, [export, busy]))
  #expect(rig.dot)
}

@MainActor
@Test func anAnswerThatSkippedChecksEndsNoAcknowledgment() {
  let lookups = Said(text: "1 failed lookup is past its retry time", cause: "failed up to 1")
  let unread = Said(text: "the cache cannot be read (DatabaseError)", partial: true)
  let rig = AcknowledgeRig()
  rig.give(answer(.linernotes, 1, [lookups]), to: .linernotes)
  rig.acknowledge(.linernotes)
  rig.next(answer(.linernotes, 1, [unread]), to: .linernotes)
  #expect(rig.dot)
  rig.next(answer(.linernotes, 1, [lookups]), to: .linernotes)
  #expect(!rig.dot)
}

@MainActor
@Test func aHealthyToolEndsOnlyItsOwnAcknowledgments() {
  let rig = AcknowledgeRig()
  rig.give(answer(.store, 1, [conflict]))
  rig.acknowledge()
  rig.give(answer(.relay, 1, [agent]), to: .relay)
  rig.acknowledge(.relay)
  // The store cannot look just now, so only its acknowledgment remembers its conflict.
  rig.next(answer(.store, 2, [Said(text: "unread", kind: "cannot judge")]))
  rig.next(answer(.relay, 0, []), to: .relay)
  rig.next(answer(.store, 1, [conflict]))
  #expect(rig.isQuiet())
  #expect(!rig.dot)
  rig.next(answer(.relay, 1, [agent]), to: .relay)
  #expect(rig.dot)
}

@MainActor
@Test func aCheckThatCouldNotJudgeAndLaterFailsIsWorse() {
  let rig = AcknowledgeRig()
  let unsure = Said(text: "the agent", kind: "cannot judge")
  rig.give(answer(.store, 2, [unsure]))
  #expect(rig.line().problemLights == [.unknown])
  rig.acknowledge()
  rig.next(answer(.store, 1, [Said(text: "the agent")]))
  #expect(rig.line().problemLights == [.attention])
  #expect(rig.dot)
}

@MainActor
@Test func acknowledgeAllIsOfferedFromTwoRowsAndTakesInEach() {
  let rig = AcknowledgeRig()
  rig.give(answer(.store, 1, [conflict, export]))
  #expect(!rig.ready.offersAcknowledgeAll)  // two failures, and one row to click
  rig.give(answer(.relay, 1, [agent]), to: .relay)
  #expect(rig.ready.offersAcknowledgeAll && rig.ready.acknowledgeable == 2)
  rig.controller.acknowledge(rig.ready.health)
  #expect(!rig.dot)
  #expect(!rig.ready.offersAcknowledgeAll)
  #expect(rig.ready.health.map(\.control) == [.undo, .undo, .none])
}

extension HealthLine {
  /// The light each of its failures is remembered at.
  fileprivate var problemLights: [MenubarKitCore.Light] { problems.map(\.light) }
}
