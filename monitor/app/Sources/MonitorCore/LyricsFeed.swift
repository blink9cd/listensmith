import Foundation

/// What the Monitor knows of the current track's lyrics.
public enum LyricsState: Equatable, Sendable {
  /// Nothing usable: no track, the fetch still running, failed, or its answer undecodable.
  /// The menu shows no lyrics section and the bar no line.
  case unknown
  /// The relay's answer for the track.
  case loaded(LyricsDoc)
}

/// Fetches the lyrics of the track the menu shows, once per track, from the relay's
/// `/lyrics/<key>`.
@MainActor
public final class LyricsFeed {
  /// How long a fetch may take before it counts as failed.
  public static let timeoutSeconds: Double = 10
  /// The largest answer accepted; a song's lyrics are a few kilobytes.
  public static let maxBytes = 1_048_576

  /// The lyrics of the key followed.
  public private(set) var state = LyricsState.unknown
  /// The key followed, or nil when none is.
  public private(set) var key: String?
  /// Called after each change to `state`.
  public var onChange: (@MainActor () -> Void)?

  private let settings: MonitorSettings
  private let fetcher: any HTTPFetcher
  /// The fetch in flight, if any.
  private var handle: (any Cancellable)?
  /// Bumped on every new key and stop, so an answer for an older key does nothing.
  private var generation = 0

  /// A feed of `settings`' relay lyrics through `fetcher`.
  public init(settings: MonitorSettings, fetcher: any HTTPFetcher) {
    self.settings = settings
    self.fetcher = fetcher
  }

  /// Follow `key`: a different key drops the fetch in flight and the lyrics held, then
  /// fetches when it is not nil. The same key does nothing, so a failed fetch is tried
  /// again only on the next track.
  public func follow(key: String?) {
    guard key != self.key else { return }
    forget()
    self.key = key
    if state != .unknown {
      state = .unknown
      onChange?()
    }
    guard let key else { return }
    let current = generation
    handle = fetcher.fetch(
      settings.lyricsURL(key: key), timeoutSeconds: Self.timeoutSeconds, maxBytes: Self.maxBytes
    ) { [weak self] outcome in
      guard let self, self.generation == current else { return }
      self.take(outcome)
    }
  }

  /// Cancel the fetch in flight and forget the key and its lyrics, without telling the
  /// listener, so following the same key afterward fetches it afresh.
  public func stop() {
    forget()
    key = nil
    state = .unknown
  }

  /// Cancel the fetch in flight; nothing from it counts after.
  private func forget() {
    generation += 1
    handle?.cancel()
    handle = nil
  }

  /// Keep a decodable answer; anything else leaves the lyrics unknown.
  private func take(_ outcome: FetchOutcome) {
    handle = nil
    guard case .fetched(let data) = outcome, let doc = LyricsDoc.decode(data) else { return }
    state = .loaded(doc)
    onChange?()
  }
}
