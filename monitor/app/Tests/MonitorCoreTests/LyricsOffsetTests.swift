import Foundation
import Testing

@testable import MonitorCore

// The lyrics nudge's pure pieces (its text, the token file's rules, the save address) and
// the nudger that posts one step to the relay.

// MARK: the nudge's text

@Test(arguments: [
  (500, "+0.50 s"), (-250, "-0.25 s"), (0, "0.00 s"), (250, "+0.25 s"), (-1500, "-1.50 s"),
  (60000, "+60.00 s"),
])
func theNudgeReadsSignedInSecondsWithTwoDecimals(milliseconds: Int, text: String) {
  #expect(NudgeText.format(milliseconds) == text)
}

@Test func theRowAndItsButtonsReadAsTheOwnerWorded() {
  #expect(MenuText.lyricsTiming == "Lyrics timing")
  #expect(NudgeStep.earlier.title == "Earlier")
  #expect(NudgeStep.later.title == "Later")
  #expect(NudgeStep.reset.title == "Reset")
}

@Test func voiceOverNamesEachButtonWithItsRow() {
  #expect(NudgeStep.earlier.accessibilityLabel == "Lyrics earlier")
  #expect(NudgeStep.later.accessibilityLabel == "Lyrics later")
  #expect(NudgeStep.reset.accessibilityLabel == "Reset lyrics timing")
}

@Test func eachStepSendsTheRelaysWord() {
  #expect(NudgeStep.allCases.map(\.rawValue) == ["earlier", "later", "reset"])
}

// MARK: the save address

@Test func theSaveAddressIsTheRelaysLoopbackOriginOnItsPort() {
  #expect(
    Sample.settings.lyricsOffsetURL?.absoluteString == "http://127.0.0.1:47832/1/lyrics-offset")
}

@Test func aNamedHostStillSavesToLoopbackOnTheSamePort() throws {
  let named = MonitorSettings(
    format: 1, python: "/opt/sample/bin/python3", listensmith: "/opt/sample/listensmith.py",
    scrobbler: nil, relayURL: try #require(URL(string: "http://localhost:51000/")))
  #expect(named.lyricsOffsetURL?.absoluteString == "http://127.0.0.1:51000/1/lyrics-offset")
}

/// Settings whose relay is at `relay`.
private func settings(relay: String) throws -> MonitorSettings {
  MonitorSettings(
    format: 1, python: "/opt/sample/bin/python3", listensmith: "/opt/sample/listensmith.py",
    scrobbler: nil, relayURL: try #require(URL(string: relay)))
}

// The relay takes a write only with `Host` exactly `127.0.0.1:<port>`, and a default port
// is left out of `Host`, so a relay address without its port has nowhere to save.
@Test(arguments: ["http://localhost/", "https://localhost/", "http://127.0.0.1/"])
func aRelayURLWithoutAPortHasNoSaveAddress(relay: String) throws {
  #expect(try settings(relay: relay).lyricsOffsetURL == nil)
}

// MARK: the now frame's field

@Test func theFramesOffsetDecodesAndAMissingOneReadsAsZero() throws {
  let saved = try #require(
    RelayView.decode("{\"state\": \"playing\", \"key\": \"k\", \"lyrics_offset_ms\": -750}"))
  #expect(saved.lyricsOffsetMs == -750)
  let older = try #require(RelayView.decode("{\"state\": \"playing\"}"))
  #expect(older.lyricsOffsetMs == 0)
  #expect(RelayView(state: .idle).lyricsOffsetMs == 0)
}

// MARK: the token file

@Test func theTokenFileSitsUnderTheGivenHome() {
  let paths = MonitorPaths(home: URL(fileURLWithPath: "/home-for-test", isDirectory: true))
  #expect(paths.tokenFile.path == "/home-for-test/.config/listensmith/token")
}

@Test func aTokenIsSixtyFourLowercaseHexWithOneOptionalNewline() {
  #expect(TokenFile.token(in: Data(Sample.token.utf8)) == Sample.token)
  #expect(TokenFile.token(in: Data((Sample.token + "\n").utf8)) == Sample.token)
}

@Test(arguments: [
  String(repeating: "0F", count: 32), String(repeating: "0f", count: 31),
  String(repeating: "0f", count: 33), String(repeating: "0f", count: 32) + "\n\n",
  " " + String(repeating: "0f", count: 32), String(repeating: "zz", count: 32), "",
])
func anythingElseHoldsNoToken(text: String) {
  #expect(TokenFile.token(in: Data(text.utf8)) == nil)
}

@Test func bytesThatAreNotUTF8HoldNoToken() {
  #expect(TokenFile.token(in: Data([0xff, 0xfe])) == nil)
}

@Test func aPrivateRegularFileOfTheUserMayBeRead() {
  for permissions: UInt16 in [0o600, 0o400] {
    #expect(
      TokenFile.refusal(
        isRegularFile: true, ownerID: 501, userID: 501, permissions: permissions) == nil)
  }
}

@Test func anUnsafeFileIsRefusedByItsRule() {
  #expect(
    TokenFile.refusal(isRegularFile: false, ownerID: 501, userID: 501, permissions: 0o600)
      == "must be a regular file")
  #expect(
    TokenFile.refusal(isRegularFile: true, ownerID: 0, userID: 501, permissions: 0o600)
      == "must be owned by the current user")
  #expect(
    TokenFile.refusal(isRegularFile: true, ownerID: 501, userID: 501, permissions: 0o644)
      == "must be readable by its owner only (mode 600); its mode is 644")
  #expect(
    TokenFile.refusal(isRegularFile: true, ownerID: 501, userID: 501, permissions: 0o620)
      == "must be readable by its owner only (mode 600); its mode is 620")
}

// MARK: the nudger

/// The relay's 200 answer saving `milliseconds`.
private func saved(_ milliseconds: Int) -> FetchOutcome {
  .fetched(Data("{\"lyrics_offset_ms\": \(milliseconds)}".utf8))
}

/// A nudger over a fake poster and token reader, keeping every outcome.
@MainActor
private final class Rig {
  let poster = FakePoster()
  let tokens = FakeTokenReader()
  let nudger: LyricsNudger
  var outcomes: [NudgeOutcome] = []

  init(settings: MonitorSettings = Sample.settings) {
    nudger = LyricsNudger(settings: settings, poster: poster, tokens: tokens)
  }

  /// Send `step` for `key`, keeping the outcome.
  func send(_ step: NudgeStep, key: String = "k-7f3a") {
    nudger.send(step, key: key) { [unowned self] in self.outcomes.append($0) }
  }
}

@MainActor
@Test func aStepPostsTheKeyAndWordWithTheTokenToTheLoopbackOrigin() throws {
  let rig = Rig()
  rig.send(.earlier)
  let request = try #require(rig.poster.requests.first?.request)
  #expect(request.url.absoluteString == "http://127.0.0.1:47832/1/lyrics-offset")
  #expect(request.headers["Authorization"] == "Token \(Sample.token)")
  #expect(request.headers["Content-Type"] == "application/json")
  #expect(request.timeoutSeconds == LyricsNudger.timeoutSeconds)
  #expect(request.maxBytes == LyricsNudger.maxBytes)
  let body = try #require(
    JSONSerialization.jsonObject(with: request.body) as? [String: String])
  #expect(body == ["key": "k-7f3a", "step": "earlier"])
  #expect(rig.tokens.reads == 1)
}

@MainActor
@Test func eachStepReadsTheTokenAfresh() {
  let rig = Rig()
  rig.send(.later)
  rig.send(.reset)
  #expect(rig.tokens.reads == 2)
  #expect(rig.poster.requests.count == 2)
}

@MainActor
@Test func aTwoHundredGivesTheSavedNudge() {
  let rig = Rig()
  rig.send(.later)
  rig.poster.answer(.fetched(Data(#"{"lyrics_offset_ms": -250}"#.utf8)))
  #expect(rig.outcomes == [.saved(-250)])
}

@MainActor
@Test func aFailureOrAnUnreadableAnswerSavesNothing() {
  let rig = Rig()
  rig.send(.later)
  rig.poster.answer(.failed("the relay answered HTTP 409"))
  rig.send(.later)
  rig.poster.answer(.fetched(Data(#"{"lyrics_offset_ms": "soon"}"#.utf8)))
  #expect(
    rig.outcomes == [
      .failed("the relay answered HTTP 409"), .failed("the relay's answer is not a lyrics offset"),
    ])
}

@MainActor
@Test func aRefusedTokenPostsNothing() {
  let rig = Rig()
  rig.tokens.answer = .refused("must be a regular file")
  rig.send(.earlier)
  #expect(rig.poster.requests.isEmpty)
  #expect(rig.outcomes == [.failed("token file: must be a regular file")])
}

@MainActor
@Test func onlyTheNewestPostsAnswerCountsWhateverOrderTheyArrive() {
  let rig = Rig()
  rig.send(.earlier)
  rig.send(.earlier)
  // The newer post's answer first, then the older one's, which the relay saved before it.
  rig.poster.answer(saved(750), at: 1)
  rig.poster.answer(saved(500), at: 0)
  #expect(rig.outcomes == [.saved(750)])
}

@MainActor
@Test func anOlderPostsAnswerBeforeTheNewestsIsDroppedToo() {
  let rig = Rig()
  rig.send(.earlier)
  rig.send(.later)
  rig.poster.answer(.failed("the relay answered HTTP 409"), at: 0)
  rig.poster.answer(saved(0), at: 1)
  #expect(rig.outcomes == [.saved(0)])
}

@MainActor
@Test func stoppingCancelsEveryPostAndDropsTheirAnswers() {
  let rig = Rig()
  rig.send(.earlier)
  rig.poster.answer(saved(250))
  rig.send(.later)
  rig.send(.reset)
  rig.nudger.stop()
  #expect(!rig.poster.requests[0].handle.canceled)
  #expect(rig.poster.requests[1].handle.canceled)
  #expect(rig.poster.requests[2].handle.canceled)
  rig.poster.answer(saved(0), at: 2)
  #expect(rig.outcomes == [.saved(250)])
}

@MainActor
@Test func aRelayWithoutAPortTakesNoStepAndSaysNothing() throws {
  let rig = Rig(settings: try settings(relay: "http://localhost/"))
  rig.send(.earlier)
  #expect(rig.poster.requests.isEmpty)
  #expect(rig.tokens.reads == 0)
  #expect(rig.outcomes.isEmpty)
}

@MainActor
@Test func anAnswerAfterTheNudgerIsGoneDoesNothing() {
  let poster = FakePoster()
  var nudger: LyricsNudger? = LyricsNudger(
    settings: Sample.settings, poster: poster, tokens: FakeTokenReader())
  var outcomes: [NudgeOutcome] = []
  nudger?.send(.reset, key: "k-7f3a") { outcomes.append($0) }
  nudger = nil
  poster.answer(.fetched(Data(#"{"lyrics_offset_ms": 0}"#.utf8)))
  #expect(outcomes.isEmpty)
  #expect(nudger == nil)
}
