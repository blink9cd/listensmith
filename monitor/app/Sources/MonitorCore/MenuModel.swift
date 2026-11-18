import Foundation

/// The words the menu uses.
public enum MenuText {
  /// The now-playing line when the relay is idle or names no track.
  public static let nothingPlaying = "Nothing playing"
  /// The now-playing line before the first view arrives.
  public static let connecting = "Connecting to the relay"
  /// The now-playing line while the stream is down.
  public static let unreachable = "The relay is not answering"
  /// The title of a track the relay names without one.
  public static let unknownTitle = "Unknown title"
  /// The one row when there is no settings file.
  public static let noSettings = "Not set up yet: run python listensmith.py monitor install"
  /// The start of the one row when the settings file was refused.
  public static let badSettingsPrefix = "The settings could not be read: "
  /// Between the album and the year.
  public static let albumYearSeparator = " · "
  /// The note over lyrics the relay has without timing.
  public static let untimedNote = "Lyrics not synced · scroll to read"
  /// The note when the relay has no lyrics for the track.
  public static let noLyricsNote = "No lyrics found"
  /// The item opening the Settings window.
  public static let preferencesItem = "Settings…"
  /// The mark drawn before an item's shortcut key.
  public static let commandMark = "⌘"

  /// How an item shows its Command-key shortcut: the mark, then `key` uppercased, as a
  /// menu does; a key with no case, such as ",", shows as it is.
  public static func shortcutLabel(_ key: Character) -> String {
    commandMark + String(key).uppercased()
  }
}

/// The lyric line beside the menu-bar glyph: a state symbol, then the current line or a mark.
public struct BarLine: Equatable, Sendable {
  /// Whether the track plays or is held still, the symbol leading the slot.
  public let state: BarPlayState
  /// The current line's words, or the mark standing in for them.
  public let content: LyricContent

  /// Whether it shows dimmed, as it does while the track is held still.
  public var dimmed: Bool { state == .paused }

  /// The words an accessibility client reads: the state, then the content.
  public var spokenText: String { "\(state.spokenName), \(content.spokenText)" }
}

/// The lyrics section under the track in the menu.
public enum LyricsSection: Equatable, Sendable {
  /// Timed lyrics in a box following the current line: a row per stamp, a mark for a
  /// wordless line and for the end; the current one's index, nil before the first line; and
  /// whether the box follows it or holds where the user scrolled.
  case timed(lines: [LyricContent], current: Int?, following: Bool)
  /// Lyrics without timing: a one-line note over the full text.
  case untimed(note: String, text: String)
  /// The relay has no lyrics: a one-line note.
  case none(note: String)
}

/// Clock text for a position or a length.
public enum TimeText {
  /// `seconds` as `m:ss`, or `h:mm:ss` from an hour on; whole seconds, never negative.
  public static func format(_ seconds: Double) -> String {
    let whole = Int(max(seconds, 0).rounded(.down))
    let (hours, minutes, secs) = (whole / 3600, whole / 60 % 60, whole % 60)
    let tail = String(format: "%02d", secs)
    return hours > 0
      ? "\(hours):\(String(format: "%02d", minutes)):\(tail)" : "\(minutes):\(tail)"
  }
}

/// The track at the top of the menu: cover, title with its heart, artist, album, and year,
/// and the progress bar with its two times.
public struct TrackLine: Equatable, Sendable {
  /// The title, or a placeholder.
  public let title: String
  /// The artist, or empty.
  public let artist: String
  /// "Album · Year", either alone, or empty.
  public let albumLine: String
  /// Whether the heart shows.
  public let favorited: Bool
  /// Whether the track is held still (paused or stale).
  public let paused: Bool
  /// The elapsed time, counted on from the view's arrival.
  public let elapsedText: String
  /// The track's length, when known.
  public let durationText: String?
  /// How far through, 0 to 1, when the length is known and above zero.
  public let progress: Double?
  /// The cover, `<relay>/art/<key>`, when the relay has art.
  public let coverURL: URL?
}

/// What the top of the menu shows.
public enum NowPlayingLine: Equatable, Sendable {
  /// One line of text in place of a track.
  case message(String)
  /// A track.
  case track(TrackLine)
}

/// The menu of a configured Monitor: the track, the health rows, and the page's address.
public struct ReadyMenu: Equatable, Sendable {
  /// The top section.
  public let nowPlaying: NowPlayingLine
  /// The health rows, one per tool the settings can ask, in order.
  public let health: [HealthRow]
  /// The live page, for Open Live Page.
  public let pageURL: URL
  /// The address Copy Page Address for a Tablet puts on the pasteboard: the relay's own
  /// first `page` row off loopback from its status answer, which it derives from its
  /// config; before that answer, or without a `page` row, `relay_url` with a loopback host
  /// swapped for the Mac's name (`TabletAddress`). Nil when the relay lists loopback pages
  /// only, bound to this Mac, so no tablet can reach it and the item is disabled.
  public let tabletAddress: String?
  /// The lyrics under the track, or nil when switched off, with no track, or while the
  /// lyrics are unknown.
  public let lyrics: LyricsSection?
}

/// Everything the menu draws, worked out from the settings, the board, and the stream.
public struct MenuModel: Equatable, Sendable {
  /// What the menu holds above its Quit item.
  public enum Content: Equatable, Sendable {
    /// No usable settings: one row explaining why.
    case unconfigured(String)
    /// The full menu.
    case ready(ReadyMenu)
  }

  /// Whether the menu-bar glyph shows its orange dot.
  public let attention: Bool
  /// What the menu holds.
  public let content: Content
  /// The lyric line beside the glyph, or nil when the glyph shows alone.
  public let barLine: BarLine?

  /// Whether a track is playing now, not paused, stale or idle: the glyph's center is
  /// filled while it is and hollow otherwise (a placeholder for an icon of its own).
  public var playing: Bool {
    guard case .ready(let ready) = content, case .track(let line) = ready.nowPlaying else {
      return false
    }
    return !line.paused
  }

  /// The one-row menu for `problem`; the dot shows, since nothing can be watched.
  public static func unconfigured(_ problem: SettingsProblem) -> MenuModel {
    switch problem {
    case .missing:
      MenuModel(attention: true, content: .unconfigured(MenuText.noSettings), barLine: nil)
    case .invalid(let reason):
      MenuModel(
        attention: true, content: .unconfigured(MenuText.badSettingsPrefix + reason),
        barLine: nil)
    }
  }

  /// The full menu at `now`, from `settings`, `board`, the stream's `feed`, and `hostName`,
  /// the Mac's name a tablet reaches it by; no lyrics yet (`addingLyrics` lays them on).
  public static func build(
    settings: MonitorSettings, board: HealthBoard, feed: FeedState, now: Double,
    hostName: String
  ) -> MenuModel {
    let ready = ReadyMenu(
      nowPlaying: nowPlaying(
        settings: settings, status: feed.status, latest: feed.latest, now: now),
      health: board.rows, pageURL: settings.pageURL,
      tabletAddress: tabletAddress(board: board, settings: settings, hostName: hostName),
      lyrics: nil)
    return MenuModel(attention: board.needsAttention, content: .ready(ready), barLine: nil)
  }

  /// What Copy Page Address for a Tablet copies (`ReadyMenu.tabletAddress`).
  private static func tabletAddress(
    board: HealthBoard, settings: MonitorSettings, hostName: String
  ) -> String? {
    if board.relayPageAddresses.isEmpty {
      return TabletAddress.address(for: settings.relayURL, hostName: hostName)
    }
    return board.relayPageAddress
  }

  /// The top section: a message until a view with a track arrives, then the track.
  private static func nowPlaying(
    settings: MonitorSettings, status: FeedStatus, latest: ArrivedView?, now: Double
  ) -> NowPlayingLine {
    guard let latest else {
      return .message(status == .unreachable ? MenuText.unreachable : MenuText.connecting)
    }
    guard latest.view.state != .idle, let track = latest.view.track else {
      return .message(MenuText.nothingPlaying)
    }
    return .track(trackLine(track, latest, settings: settings, now: now))
  }

  /// The track line for `track` in `arrived`'s view, at `now`.
  private static func trackLine(
    _ track: RelayTrack, _ arrived: ArrivedView, settings: MonitorSettings, now: Double
  ) -> TrackLine {
    let view = arrived.view
    let elapsed = arrived.position(at: now)
    let duration = track.durationSeconds
    let albumParts = [track.album, track.year.map(String.init)].compactMap(\.self)
    return TrackLine(
      title: track.title ?? MenuText.unknownTitle, artist: track.artist ?? "",
      albumLine: albumParts.joined(separator: MenuText.albumYearSeparator),
      favorited: track.favorited ?? false, paused: view.state != .playing,
      elapsedText: TimeText.format(elapsed), durationText: duration.map(TimeText.format),
      progress: duration.flatMap { $0 > 0 ? elapsed / $0 : nil },
      coverURL: coverURL(view, settings: settings))
  }

  /// The cover's address, when the view says the relay has art for its key.
  private static func coverURL(_ view: RelayView, settings: MonitorSettings) -> URL? {
    guard view.art == true, let key = view.key else { return nil }
    return settings.artURL(key: key)
  }
}
