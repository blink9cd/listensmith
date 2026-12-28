import Foundation
import protocol MenubarKitCore.Cancellable

/// What the Monitor knows of the current track's lyrics.
public enum LyricsState: Equatable, Sendable {
  /// Nothing usable: no track, the fetch still running, failed, or its answer undecodable.
  /// The menu shows no lyrics section and the bar no line.
  case unknown
  /// The relay's answer for the track.
  case loaded(LyricsDoc)
}

/// Fetches the lyrics of the track the menu shows, once per track and saved nudge, from the
/// relay's `/lyrics/<key>`.
@MainActor
public final class LyricsFeed {
  /// How long a fetch may take before it counts as failed.
  public static let timeoutSeconds: Double = 10
  /// The largest answer accepted; matches `relay`'s 2 MiB supplement cap for podcast transcripts.
  public static let maxBytes = 2_097_152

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

  /// The saved lyrics nudge of the key followed, in milliseconds, as the relay last said.
  public private(set) var offsetMs = 0
  /// Whether the key followed had auto-fetched cached lyrics, as the relay last said.
  public private(set) var lyricsCached = false
  /// The supplement lyrics revision of the key followed, as the relay last said.
  public private(set) var lyricsRev = 0

  /// Follow `key`, whose saved nudge the relay gives as `offsetMs`, auto-fetch cache flag as
  /// `lyricsCached`, and supplement revision as `lyricsRev`: a different key drops the fetch
  /// in flight and the lyrics held, then fetches when it is not nil. The same key with a
  /// changed nudge, auto-fetch cache state, or supplement revision fetches afresh, keeping the
  /// lyrics shown until the answer; when unchanged it does nothing, so a failed fetch is tried
  /// again only on the next track, nudge, cache, or revision change.
  public func follow(
    key: String?, offsetMs: Int = 0, lyricsCached: Bool = false, lyricsRev: Int = 0
  ) {
    if key == self.key {
      guard
        offsetMs != self.offsetMs || lyricsCached != self.lyricsCached
          || lyricsRev != self.lyricsRev
      else { return }
      self.offsetMs = offsetMs
      self.lyricsCached = lyricsCached
      self.lyricsRev = lyricsRev
      fetch()
      return
    }
    forget()
    self.key = key
    self.offsetMs = offsetMs
    self.lyricsCached = lyricsCached
    self.lyricsRev = lyricsRev
    if state != .unknown {
      state = .unknown
      onChange?()
    }
    fetch()
  }

  /// The relay saved `offsetMs` as the nudge of the track `key` names: when that is the key
  /// followed, keep it and fetch its lyrics afresh, so the next frame's same nudge fetches
  /// nothing more. Another key's answer, the track having changed, does nothing.
  public func saved(offsetMs: Int, forKey key: String) {
    guard key == self.key else { return }
    self.offsetMs = offsetMs
    fetch()
  }

  /// Fetch the key followed, dropping any fetch in flight; nothing with no key. The lyrics
  /// held stay until a decodable answer replaces them.
  private func fetch() {
    guard let key else { return }
    forget()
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
    offsetMs = 0
    lyricsCached = false
    lyricsRev = 0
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
