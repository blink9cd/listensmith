import Foundation
import protocol MenubarKitCore.Cancellable

// The lyrics nudge (item 46): the Lyrics timing row's steps and text, the store's token
// file rules, and the nudger that posts one step to the relay's `/1/lyrics-offset`. The
// relay owns the step's size and the saved table; the Monitor sends a word and shows the
// answer, and never shifts a stamp itself.

/// One click of the Lyrics timing row, sent to the relay as its word.
public enum NudgeStep: String, Sendable, CaseIterable {
  /// Lyrics sooner: the relay adds its step to the nudge.
  case earlier
  /// Lyrics later: the relay takes its step off the nudge.
  case later
  /// Back to no nudge.
  case reset

  /// The button's title, the owner's word.
  public var title: String {
    switch self {
    case .earlier: MenuText.nudgeEarlier
    case .later: MenuText.nudgeLater
    case .reset: MenuText.nudgeReset
    }
  }

  /// What VoiceOver reads for the button: the title alone would not name the row.
  public var accessibilityLabel: String {
    switch self {
    case .earlier: MenuText.nudgeEarlierSpoken
    case .later: MenuText.nudgeLaterSpoken
    case .reset: MenuText.nudgeResetSpoken
    }
  }
}

/// The current nudge as the row shows it.
public enum NudgeText {
  /// The nudge is in milliseconds; the row shows seconds.
  static let millisecondsPerSecond: Double = 1000

  /// `milliseconds` as signed seconds with two decimals: `+0.50 s`, `-0.25 s`, and
  /// `0.00 s` with no sign for no nudge.
  public static func format(_ milliseconds: Int) -> String {
    guard milliseconds != 0 else { return "0.00 s" }
    return String(format: "%+.2f s", Double(milliseconds) / millisecondsPerSecond)
  }
}

/// The Lyrics timing row under the track: shown only while the track has timed lyrics.
public struct LyricsTimingRow: Equatable, Sendable {
  /// The saved nudge, as `NudgeText` writes it.
  public let offsetText: String

  /// A row showing `offsetText`.
  public init(offsetText: String) {
    self.offsetText = offsetText
  }
}

/// The rules of the store's write token file, restating `store_token`'s: what it holds and
/// when it may be read. Where it sits is `Layout.tokenFile`. The live layer does the reading.
public enum TokenFile {
  /// The largest file read; a token file is 65 bytes, so a bigger one is not one.
  public static let maxBytes = 4096
  /// The token's length: 32 bytes as lowercase hex.
  static let tokenLength = 64
  /// The permission bits a group or other user would read or write the file through.
  static let groupOrOtherBits: UInt16 = 0o077
  /// The permission bits the mode in a refusal shows.
  static let permissionBits: UInt16 = 0o777
  /// The token's characters.
  private static let hexDigits = Set("0123456789abcdef")

  /// The token `data` holds: exactly 64 lowercase hex characters and at most one trailing
  /// newline; anything else, or bytes that are not UTF-8, hold none.
  public static func token(in data: Data) -> String? {
    guard var text = String(data: data, encoding: .utf8) else { return nil }
    if text.hasSuffix("\n") { text.removeLast() }
    guard text.count == tokenLength, text.allSatisfy(hexDigits.contains) else { return nil }
    return text
  }

  /// The rule an open file with these properties breaks, worded as the store words it, or
  /// nil when it may be read: a regular file, owned by `userID`, private to its owner.
  public static func refusal(
    isRegularFile: Bool, ownerID: UInt32, userID: UInt32, permissions: UInt16
  ) -> String? {
    if !isRegularFile { return "must be a regular file" }
    if ownerID != userID { return "must be owned by the current user" }
    if permissions & groupOrOtherBits != 0 {
      let mode = String(permissions & permissionBits, radix: 8)
      let padded = String(repeating: "0", count: max(0, 3 - mode.count)) + mode
      return "must be readable by its owner only (mode 600); its mode is \(padded)"
    }
    return nil
  }
}

/// How a step ended.
public enum NudgeOutcome: Equatable, Sendable {
  /// The relay saved the track's nudge as this many milliseconds.
  case saved(Int)
  /// Nothing was saved, for the reason given.
  case failed(String)
}

/// Posts a step for a track to the relay's `/1/lyrics-offset` with the store's token.
@MainActor
public final class LyricsNudger {
  /// How long a post may take before it counts as failed.
  public static let timeoutSeconds: Double = 5
  /// The largest answer accepted; the relay's is one small JSON object.
  public static let maxBytes = 4096
  /// The scheme word before the token in `Authorization`, the relay's and the store's.
  static let authorizationScheme = "Token"

  private let settings: MonitorSettings
  private let poster: any HTTPPoster
  private let tokens: any TokenReader
  /// The posts in flight, by a number of their own.
  private var handles: [Int: any Cancellable] = [:]
  /// The number the next post takes.
  private var nextID = 0

  /// A nudger posting to `settings`' relay through `poster`, with the token `tokens` reads.
  public init(settings: MonitorSettings, poster: any HTTPPoster, tokens: any TokenReader) {
    self.settings = settings
    self.poster = poster
    self.tokens = tokens
  }

  /// Post `step` for the track `key` names, the token read afresh, then call `done` once
  /// with the outcome, unless a newer step was posted before the answer came. A refused
  /// token posts nothing. Settings with no save address (a
  /// `relay_url` without its port) take no step and never call `done`: the only thing to
  /// report would be a setting `install` never writes.
  public func send(
    _ step: NudgeStep, key: String, done: @escaping @MainActor (NudgeOutcome) -> Void
  ) {
    guard let url = settings.lyricsOffsetURL else { return }
    let token: String
    switch tokens.readToken() {
    case .token(let read):
      token = read
    case .refused(let rule):
      done(.failed("token file: \(rule)"))
      return
    }
    let id = nextID
    nextID += 1
    let post = request(url, step: step, key: key, token: token)
    handles[id] = poster.post(post) { [weak self] outcome in
      guard let self, self.handles.removeValue(forKey: id) != nil else { return }
      // Only the newest post's answer counts. An older one's, arriving after, would put
      // back a nudge the relay has since replaced and refetch for nothing; arriving
      // before, it is replaced at once. The older posts still run: each is a click.
      guard id == self.nextID - 1 else { return }
      done(Self.outcome(of: outcome))
    }
  }

  /// Cancel every post in flight; nothing from them counts after.
  public func stop() {
    for handle in handles.values { handle.cancel() }
    handles = [:]
  }

  /// The post to `url` for `step` and `key`, carrying `token`.
  private func request(_ url: URL, step: NudgeStep, key: String, token: String) -> PostRequest {
    PostRequest(
      url: url,
      headers: [
        "Authorization": "\(Self.authorizationScheme) \(token)",
        "Content-Type": "application/json",
      ],
      body: Self.body(step, key: key), timeoutSeconds: Self.timeoutSeconds,
      maxBytes: Self.maxBytes)
  }

  /// The body `{"key": ..., "step": ...}`, its keys in a fixed order.
  static func body(_ step: NudgeStep, key: String) -> Data {
    let encoder = JSONEncoder()
    encoder.outputFormatting = .sortedKeys
    let encoded = try? encoder.encode(["key": key, "step": step.rawValue])
    return encoded ?? Data()  // coverage: ignore: a dictionary of strings always encodes
  }

  /// The relay's answer: its 200's saved nudge, or why there is none.
  static func outcome(of answer: FetchOutcome) -> NudgeOutcome {
    switch answer {
    case .failed(let reason):
      return .failed(reason)
    case .fetched(let data):
      guard let saved = try? JSONDecoder().decode(SavedOffset.self, from: data) else {
        return .failed("the relay's answer is not a lyrics offset")
      }
      return .saved(saved.lyricsOffsetMs)
    }
  }
}

/// The relay's 200 answer to a step.
private struct SavedOffset: Decodable {
  let lyricsOffsetMs: Int

  enum CodingKeys: String, CodingKey {
    case lyricsOffsetMs = "lyrics_offset_ms"
  }
}
