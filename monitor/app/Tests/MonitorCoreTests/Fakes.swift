import Foundation
import Testing

import protocol MenubarKitCore.AcknowledgmentStore
import struct MenubarKitCore.Acknowledgments
import protocol MenubarKitCore.Cancellable
import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome
import protocol MenubarKitCore.CommandRunner
import protocol MenubarKitCore.MenubarClock

@testable import MonitorCore

// Hand-written fakes for every seam. None of them runs a process, opens a connection, or
// waits on a real clock: each records what it was asked and answers when the test says.

/// A handle that records whether it was canceled.
@MainActor
final class FakeHandle: Cancellable {
  /// Whether `cancel` was called.
  private(set) var canceled = false

  func cancel() {
    canceled = true
  }
}

/// A clock whose time and timers move only when the test advances it.
@MainActor
final class FakeClock: MenubarClock {
  /// One scheduled body: its period (nil for a one-shot), next due time, and handle.
  private struct Timer {
    let period: Double?
    var due: Double
    let handle: FakeHandle
    let body: @MainActor () -> Void
  }

  /// Seconds since the fake's start.
  private(set) var now: Double = 0
  /// How long after its due time each timer fires, to stand in for a late run loop.
  var fireLateBy: Double = 0
  /// Every timer scheduled, in order, fired or not.
  private var timers: [Timer] = []

  /// The periods of the repeating timers still live.
  var repeatingPeriods: [Double] {
    timers.filter { !$0.handle.canceled }.compactMap(\.period)
  }

  /// The delay of every one-shot timer ever scheduled, in order, fired, canceled, or waiting.
  private(set) var onceDelays: [Double] = []

  func repeating(every seconds: Double, _ body: @escaping @MainActor () -> Void)
    -> any Cancellable
  {
    let handle = FakeHandle()
    timers.append(Timer(period: seconds, due: now + seconds, handle: handle, body: body))
    return handle
  }

  func once(after seconds: Double, _ body: @escaping @MainActor () -> Void) -> any Cancellable {
    let handle = FakeHandle()
    onceDelays.append(seconds)
    timers.append(Timer(period: nil, due: now + seconds, handle: handle, body: body))
    return handle
  }

  /// Move time on by `seconds`, firing every live timer that falls due on the way, in order.
  func advance(by seconds: Double) {
    let end = now + seconds
    while let index = nextDue(before: end) {
      now = timers[index].due + fireLateBy
      let timer = timers[index]
      if let period = timer.period {
        timers[index].due += period
      } else {
        timers[index].handle.cancel()
      }
      timer.body()
    }
    now = end
  }

  /// The index of the earliest live timer due at or before `end`.
  private func nextDue(before end: Double) -> Int? {
    timers.indices.filter { !timers[$0].handle.canceled && timers[$0].due <= end }
      .min { timers[$0].due < timers[$1].due }
  }
}

/// A command runner that holds each command until the test answers it.
@MainActor
final class FakeRunner: CommandRunner {
  /// The commands run, in order.
  private(set) var commands: [Command] = []
  /// The completions waiting, oldest first.
  private var waiting: [(Command, @MainActor @Sendable (CommandOutcome) -> Void)] = []

  func run(_ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void) {
    commands.append(command)
    waiting.append((command, done))
  }

  /// How many commands still wait for an answer.
  var pendingCount: Int { waiting.count }

  /// Answer the oldest waiting command whose argument line contains `marker` with `outcome`.
  func answer(containing marker: String, with outcome: CommandOutcome) {
    let match = { (command: Command) in
      command.arguments.joined(separator: " ").contains(marker)
    }
    guard let index = waiting.firstIndex(where: { match($0.0) }) else {
      Issue.record("no waiting command names \(marker)")
      return
    }
    let done = waiting.remove(at: index).1
    done(outcome)
  }

  /// Whether a command naming `marker` waits for its answer.
  func isWaiting(for marker: String) -> Bool {
    waiting.contains { $0.0.arguments.joined(separator: " ").contains(marker) }
  }

  /// Answer every waiting command, oldest first, with `outcome`.
  func answerAll(with outcome: (Command) -> CommandOutcome) {
    let all = waiting
    waiting = []
    for (command, done) in all { done(outcome(command)) }
  }
}

/// An event source that records each connection and lets the test feed or end it.
@MainActor
final class FakeEventSource: EventSource {
  /// One connection: where it went, its handlers, and its handle.
  struct Connection {
    let url: URL
    let onChunk: @MainActor @Sendable (Data) -> Void
    let onEnd: @MainActor @Sendable (String) -> Void
    let handle: FakeHandle
  }

  /// Every connection made, in order.
  private(set) var connections: [Connection] = []

  func connect(
    to url: URL, onChunk: @escaping @MainActor @Sendable (Data) -> Void,
    onEnd: @escaping @MainActor @Sendable (String) -> Void
  ) -> any Cancellable {
    let handle = FakeHandle()
    connections.append(Connection(url: url, onChunk: onChunk, onEnd: onEnd, handle: handle))
    return handle
  }

  /// Feed `text` to the newest connection, as bytes from the relay.
  func send(_ text: String) {
    connections.last?.onChunk(Data(text.utf8))
  }

  /// End the newest connection with `reason`.
  func end(_ reason: String) {
    connections.last?.onEnd(reason)
  }
}

/// A preference store held in a dictionary, recording every write.
@MainActor
final class FakePreferenceStore: PreferenceStore {
  /// One write: the key and the value set.
  struct Write: Equatable {
    let key: String
    let value: Bool
  }

  /// The values held, by key.
  private var values: [String: Bool]
  /// Every write, in order.
  private(set) var writes: [Write] = []

  /// A store already holding `values`.
  init(values: [String: Bool] = [:]) {
    self.values = values
  }

  func bool(forKey key: String) -> Bool? {
    values[key]
  }

  func set(_ value: Bool, forKey key: String) {
    writes.append(Write(key: key, value: value))
    values[key] = value
  }
}

/// A fetcher that records each request and holds it until the test answers it.
@MainActor
final class FakeFetcher: HTTPFetcher {
  /// One request: where it went, its limits, its completion, and its handle.
  struct Request {
    let url: URL
    let timeoutSeconds: Double
    let maxBytes: Int
    let done: @MainActor @Sendable (FetchOutcome) -> Void
    let handle: FakeHandle
  }

  /// Every request made, in order, answered or not.
  private(set) var requests: [Request] = []

  func fetch(
    _ url: URL, timeoutSeconds: Double, maxBytes: Int,
    done: @escaping @MainActor @Sendable (FetchOutcome) -> Void
  ) -> any Cancellable {
    let handle = FakeHandle()
    requests.append(
      Request(
        url: url, timeoutSeconds: timeoutSeconds, maxBytes: maxBytes, done: done, handle: handle))
    return handle
  }

  /// Answer the request at `index`, the newest by default, with `outcome`.
  func answer(_ outcome: FetchOutcome, at index: Int? = nil) {
    requests[index ?? requests.count - 1].done(outcome)
  }
}

/// A poster that records each request and holds it until the test answers it.
@MainActor
final class FakePoster: HTTPPoster {
  /// One post: the request, its completion, and its handle.
  struct Post {
    let request: PostRequest
    let done: @MainActor @Sendable (FetchOutcome) -> Void
    let handle: FakeHandle
  }

  /// Every post made, in order, answered or not.
  private(set) var requests: [Post] = []

  func post(
    _ request: PostRequest, done: @escaping @MainActor @Sendable (FetchOutcome) -> Void
  ) -> any Cancellable {
    let handle = FakeHandle()
    requests.append(Post(request: request, done: done, handle: handle))
    return handle
  }

  /// Answer the request at `index`, the newest by default, with `outcome`.
  func answer(_ outcome: FetchOutcome, at index: Int? = nil) {
    requests[index ?? requests.count - 1].done(outcome)
  }
}

/// A token reader answering what the test sets, counting its reads.
@MainActor
final class FakeTokenReader: TokenReader {
  /// What each read answers.
  var answer = TokenRead.token(Sample.token)
  /// How many times the token was read.
  private(set) var reads = 0

  func readToken() -> TokenRead {
    reads += 1
    return answer
  }
}

/// A global hotkey registrar recording every registration and letting tests press an action.
@MainActor
final class FakeGlobalHotkeyRegistrar: GlobalHotkeyRegistrar {
  /// One registration: the action, its callback, and its cancel handle.
  struct Registration {
    let action: GlobalHotkeyAction
    let handler: @MainActor @Sendable () -> Void
    let handle: FakeHandle
  }

  /// Every registration made, in order.
  private(set) var registrations: [Registration] = []

  /// The actions currently registered (not yet canceled).
  var activeActions: Set<GlobalHotkeyAction> {
    Set(registrations.filter { !$0.handle.canceled }.map(\.action))
  }

  func register(
    _ action: GlobalHotkeyAction, handler: @escaping @MainActor @Sendable () -> Void
  ) -> any Cancellable {
    let handle = FakeHandle()
    registrations.append(Registration(action: action, handler: handler, handle: handle))
    return handle
  }

  /// Fire the newest active registration for `action`, if one exists.
  func press(_ action: GlobalHotkeyAction) {
    registrations.last { $0.action == action && !$0.handle.canceled }?.handler()
  }
}

/// Invented sample data, shared by the suites. No real artist, album, or track.
enum Sample {
  /// An invented name for the Mac, as its Bonjour name.
  static let hostName = "sample-mac.local"

  /// An invented write token in the store's form, 64 lowercase hex characters, built so no
  /// token-shaped literal sits in the source.
  static let token = String(repeating: "0f", count: 32)

  /// The settings `monitor install` would write, with invented paths.
  static let settings = MonitorSettings(
    format: 1, python: "/opt/sample/bin/python3", listensmith: "/opt/sample/listensmith.py",
    scrobbler: "/opt/sample/scrobbler.py", relayURL: URL(string: "http://127.0.0.1:47832/")!)

  /// The settings `monitor install` writes when it finds no scrobbler: no `scrobbler` key.
  static let settingsWithoutScrobbler = MonitorSettings(
    format: 1, python: "/opt/sample/bin/python3", listensmith: "/opt/sample/listensmith.py",
    scrobbler: nil, relayURL: URL(string: "http://127.0.0.1:47832/")!)

  /// A status answer for `tool` at `exit`, with `summary` as its first reason and `rows`
  /// as its rows' JSON.
  static func status(
    _ tool: String, exit: Int, summary: String = "healthy",
    rows: String = "[[\"listens\", \"1200\"]]"
  ) -> Data {
    let reasons = exit == 0 ? "[]" : "[{\"kind\": \"needs attention\", \"text\": \"\(summary)\"}]"
    let verdict = exit == 0 ? "healthy" : "needs attention"
    return Data(
      """
      {"format": 1, "tool": "\(tool)", "exit_code": \(exit), "verdict": "\(verdict)",
       "summary": "\(summary)", "rows": \(rows), "reasons": \(reasons)}
      """.utf8)
  }

  /// A playing view of an invented track, as the relay frames it.
  static let playingFrame =
    "event: now\ndata: {\"state\":\"playing\",\"position_seconds\":102,\"rate\":1,"
    + "\"track\":{\"artist\":\"Mara Vell\",\"title\":\"Glass Harbor\","
    + "\"album\":\"Low Tide Letters\",\"duration_seconds\":268,\"media_type\":\"music\","
    + "\"year\":2019,\"favorited\":true},\"key\":\"k-7f3a\",\"art\":true}\n\n"

  /// A timed lyrics answer: lines at 101.0, 103.5, and 106.0 seconds, invented words.
  static let timedLyrics = Data(
    """
    {"kind": "timed", "lines": [{"ms": 101000, "text": "salt on the window"},
     {"ms": 103500, "text": "  lanterns low  "}, {"ms": 106000, "text": "the ferry turns"}]}
    """.utf8)

  /// The lines `timedLyrics` decodes to.
  static let timedLines = [
    TimedLine(milliseconds: 101000, text: "salt on the window"),
    TimedLine(milliseconds: 103500, text: "  lanterns low  "),
    TimedLine(milliseconds: 106000, text: "the ferry turns"),
  ]

  /// An untimed lyrics answer, invented words.
  static let untimedLyrics = Data(#"{"kind": "untimed", "text": "salt on the window"}"#.utf8)

  /// The relay's answer when it has no lyrics.
  static let noLyrics = Data(#"{"kind": "none"}"#.utf8)

  /// A `now` frame for `key` in `state` at `position`, moving at `rate`, its track
  /// `duration` seconds long, carrying `ended` and `lyrics_offset_ms` when given (an older
  /// relay sends neither).
  static func frame(
    state: String = "playing", position: Double = 102, rate: Double = 1, key: String = "k-7f3a",
    duration: Double = 268, ended: Bool? = nil, offset: Int? = nil
  ) -> String {
    let endedKey = ended.map { ",\"ended\":\($0)" } ?? ""
    let offsetKey = offset.map { ",\"lyrics_offset_ms\":\($0)" } ?? ""
    return "event: now\ndata: {\"state\":\"\(state)\",\"position_seconds\":\(position),"
      + "\"rate\":\(rate),\"track\":{\"title\":\"Glass Harbor\","
      + "\"duration_seconds\":\(duration)},\"key\":\"\(key)\",\"art\":false"
      + "\(endedKey)\(offsetKey)}\n\n"
  }
}

/// Acknowledgments kept in memory, never in the user's defaults.
@MainActor
final class FakeAcknowledgmentStore: AcknowledgmentStore {
  var kept = Acknowledgments()

  func load() -> Acknowledgments { kept }
  func save(_ acknowledgments: Acknowledgments) { kept = acknowledgments }
}
