import Foundation
import protocol MenubarKitCore.Cancellable

/// Opt-in online lookup switches mirrored from `listensmith relay` (`GET/POST /1/lookup-prefs`).
public struct LookupPrefsState: Equatable, Sendable, Decodable {
  /// Default state before the relay answers: both off, lyricsmith unavailable until confirmed.
  public static let defaults = LookupPrefsState(
    autoFetchLyrics: false, onlineLookupNotes: false, lyricsmithAvailable: false)

  /// Whether the relay auto-fetches missing lyrics via `lyricsmith fetch`.
  public let autoFetchLyrics: Bool
  /// Whether the relay fetches uncached artist and album notes on play.
  public let onlineLookupNotes: Bool
  /// Whether `lyricsmith` was discovered on this Mac.
  public let lyricsmithAvailable: Bool

  /// Whether the "Auto-fetch missing lyrics" switch should stay enabled: whenever `lyricsmith`
  /// is installed, or while the switch is already on so the user can still turn it off.
  public var canToggleAutoFetchLyrics: Bool {
    lyricsmithAvailable || autoFetchLyrics
  }

  enum CodingKeys: String, CodingKey {
    case autoFetchLyrics = "auto_fetch_lyrics"
    case onlineLookupNotes = "online_lookup_notes"
    case lyricsmithAvailable = "lyricsmith_available"
  }

  /// Build a lookup preferences snapshot.
  public init(
    autoFetchLyrics: Bool, onlineLookupNotes: Bool, lyricsmithAvailable: Bool
  ) {
    self.autoFetchLyrics = autoFetchLyrics
    self.onlineLookupNotes = onlineLookupNotes
    self.lyricsmithAvailable = lyricsmithAvailable
  }

  /// Decode a relay `/1/lookup-prefs` JSON response, or nil when malformed.
  public static func decode(_ data: Data) -> LookupPrefsState? {
    try? JSONDecoder().decode(LookupPrefsState.self, from: data)
  }
}

/// Wording for the opt-in online lookup switches and per-track never-search control.
public enum LookupPrefsText {
  /// Switch for auto-fetching missing lyrics through `lyricsmith`.
  public static let autoFetchLyrics = "Auto-fetch missing lyrics"
  /// Switch for looking up uncached artists and albums online.
  public static let onlineLookupNotes = "Online lookup for uncached artists & albums"
  /// Helper line shown when `lyricsmith` is not installed.
  public static let lyricsmithMissing = "Install lyricsmith to enable"
  /// Per-track opt-out button under Lyrics.
  public static let neverSearch = "Wrong lyrics (never search)"
}

/// Syncs `LookupPrefsState` with the relay and posts per-track never-search opt-outs.
@MainActor
public final class LookupPrefsClient {
  static let maxAnswerBytes = 1024
  static let timeoutSeconds: TimeInterval = 5

  private let prefsURL: URL?
  private let neverSearchURL: URL?
  private let fetcher: any HTTPFetcher
  private let poster: any HTTPPoster
  private let tokens: any TokenReader
  private var refreshHandle: (any Cancellable)?
  private var refreshGen = 0
  private var nextID = 0
  private var postHandles: [Int: any Cancellable] = [:]

  /// Current state last reported by the relay.
  public private(set) var current = LookupPrefsState.defaults
  /// Called whenever `current` changes.
  public var onChange: (@MainActor () -> Void)?

  /// Build a client over `settings`'s loopback relay URLs.
  public init(
    settings: MonitorSettings, fetcher: any HTTPFetcher, poster: any HTTPPoster,
    tokens: any TokenReader
  ) {
    self.prefsURL = settings.lookupPrefsURL
    self.neverSearchURL = settings.lyricsNeverSearchURL
    self.fetcher = fetcher
    self.poster = poster
    self.tokens = tokens
  }

  /// Read the relay's current lookup preferences and `lyricsmith` availability.
  public func refresh() {
    guard let prefsURL else { return }
    refreshHandle?.cancel()
    refreshGen += 1
    let gen = refreshGen
    refreshHandle = fetcher.fetch(
      prefsURL, timeoutSeconds: Self.timeoutSeconds, maxBytes: Self.maxAnswerBytes
    ) { [weak self] outcome in
      guard let self, self.refreshGen == gen else { return }
      self.refreshHandle = nil
      self.apply(outcome)
    }
  }

  /// Update `auto_fetch_lyrics` or `online_lookup_notes` on the live relay.
  public func update(autoFetchLyrics: Bool? = nil, onlineLookupNotes: Bool? = nil) {
    guard let prefsURL, case .token(let token) = tokens.readToken() else { return }
    var parts: [String] = []
    if let autoFetchLyrics {
      parts.append(#""auto_fetch_lyrics":\#(autoFetchLyrics ? "true" : "false")"#)
    }
    if let onlineLookupNotes {
      parts.append(#""online_lookup_notes":\#(onlineLookupNotes ? "true" : "false")"#)
    }
    guard !parts.isEmpty else { return }
    let body = Data(("{" + parts.joined(separator: ",") + "}").utf8)
    sendPost(url: prefsURL, token: token, body: body) { [weak self] outcome in
      self?.apply(outcome)
    }
  }

  /// Mark `key` as never-search on the relay, clearing any cached lyrics for it.
  public func markNeverSearch(key: String) {
    guard let neverSearchURL, !key.isEmpty,
      case .token(let token) = tokens.readToken(),
      let body = try? JSONEncoder().encode(["key": key])
    else { return }
    sendPost(url: neverSearchURL, token: token, body: body) { _ in }
  }

  /// Cancel every in-flight lookup-prefs or never-search request.
  public func stop() {
    refreshGen += 1
    refreshHandle?.cancel()
    refreshHandle = nil
    for handle in postHandles.values { handle.cancel() }
    postHandles.removeAll()
  }

  private func sendPost(
    url: URL, token: String, body: Data,
    done: @escaping @MainActor @Sendable (FetchOutcome) -> Void
  ) {
    let request = PostRequest(
      url: url,
      headers: [
        "Authorization": "Token \(token)",
        "Content-Type": "application/json",
      ],
      body: body,
      timeoutSeconds: Self.timeoutSeconds,
      maxBytes: Self.maxAnswerBytes)
    nextID += 1
    let id = nextID
    postHandles[id] = poster.post(request) { [weak self] outcome in
      guard let self, self.postHandles.removeValue(forKey: id) != nil else { return }
      done(outcome)
    }
  }

  private func apply(_ outcome: FetchOutcome) {
    guard case .fetched(let data) = outcome, let decoded = LookupPrefsState.decode(data)
    else { return }
    if decoded != current {
      current = decoded
      onChange?()
    }
  }
}
