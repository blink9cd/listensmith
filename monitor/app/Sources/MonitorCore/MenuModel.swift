import Foundation

import struct MenubarKitCore.Acknowledgments
import enum MenubarKitCore.BarDot
import enum MenubarKitCore.BarSpeech
import enum MenubarKitCore.WhenEmpty

/// The words the menu uses.
public enum MenuText {
  /// The line under SONG, and under LYRICS, when the relay is idle or names no track.
  public static let nothingPlaying = "Nothing playing"
  /// The now-playing line before the first view arrives.
  public static let connecting = "Connecting to the relay"
  /// The now-playing line while the stream is down.
  public static let unreachable = "The relay is not answering"
  /// The title of a track the relay names without one.
  public static let unknownTitle = "Unknown title"
  /// The one row when there is no settings file.
  public static let noSettings = "Not set up yet: open Setup & Doctor"
  /// The start of the one row when the settings file was refused.
  public static let badSettingsPrefix = "The settings could not be read: "
  /// Between the album and the year.
  public static let albumYearSeparator = " · "
  /// The note over lyrics the relay has without timing.
  public static let untimedNote = "Lyrics not synced · scroll to read"
  /// The note when the relay has no lyrics for the track.
  public static let noLyricsNote = "No lyrics found"
  /// The label of the row nudging timed lyrics sooner or later.
  public static let lyricsTiming = "Lyrics timing"
  /// The Lyrics timing row's button showing lyrics sooner.
  public static let nudgeEarlier = "Earlier"
  /// The Lyrics timing row's button showing lyrics later.
  public static let nudgeLater = "Later"
  /// The Lyrics timing row's button taking the nudge back to none.
  public static let nudgeReset = "Reset"
  /// What VoiceOver reads for the button showing lyrics sooner.
  public static let nudgeEarlierSpoken = "Lyrics earlier"
  /// What VoiceOver reads for the button showing lyrics later.
  public static let nudgeLaterSpoken = "Lyrics later"
  /// What VoiceOver reads for the button taking the nudge back to none.
  public static let nudgeResetSpoken = "Reset lyrics timing"
  /// The heading over the track, or the line standing in for one.
  public static let songHeader = "SONG"
  /// The heading over the lyrics box.
  public static let lyricsHeader = "LYRICS"
  /// The heading over the health rows.
  public static let healthHeader = "HEALTH"
  /// The Settings heading over Start at login.
  public static let listensmithHeader = "LISTENSMITH"
  /// The switch for the app's own login agent.
  public static let startAtLogin = "Start at login"
  /// The item opening the Settings window: carries an ellipsis as every window-opening item does.
  public static let preferencesItem = "Settings…"
  /// A switch command ran past its timeout.
  public static let timedOut = "timed out"

  /// A switch command that never started, for `reason`.
  public static func couldNotStart(_ reason: String) -> String {
    "could not start: \(reason)"
  }

  /// A switch command that failed and said nothing, by its exit `code`.
  public static func exitCode(_ code: Int32) -> String {
    "exit \(code)"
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
  /// wordless line (the outro's included), then the end mark, current only once the relay
  /// says ended; the current one's index, nil before the first line; and whether the box
  /// follows it or holds where the user scrolled.
  case timed(lines: [LyricContent], current: Int?, following: Bool)
  /// Lyrics without timing: a one-line note over the full text, then one mark row, the gap
  /// mark until the relay says ended and the end mark after.
  case untimed(note: String, text: String, mark: LyricMark)
  /// The relay has no lyrics: a one-line note, then one mark row, as for untimed lyrics.
  case none(note: String, mark: LyricMark)
  /// No track is shown: a one-line note, so the header stays.
  case noTrack(note: String)
  /// The track's lyrics are still loading: the header alone.
  case loading

  /// Whether the section is empty: no track is shown. Loading is not empty: it keeps the
  /// header alone for the moment a new track's lyrics take to arrive, so it does not blink.
  public var isEmpty: Bool {
    if case .noTrack = self { return true }
    return false
  }

  /// What the section shows when empty: its note, `Nothing
  /// playing`, which the kit draws as a `MessageLine` under the heading. With content it is
  /// never read, and names `MenuText.nothingPlaying`, the line it shows without a track.
  public var whenEmpty: WhenEmpty {
    guard case .noTrack(let note) = self else { return .message(MenuText.nothingPlaying) }
    return .message(note)
  }
}

/// Clock text for a position or a length.
public enum TimeText {
  /// `seconds` as `m:ss`, or `h:mm:ss` from an hour on; whole seconds, never negative.
  public static func format(_ seconds: Double) -> String {
    guard seconds.isFinite, seconds > 0 else { return "0:00" }
    let capped = min(seconds.rounded(.down), Double(Int.max / 2))
    let whole = Int(capped)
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
  /// The track's length in seconds, when known.
  public let durationSeconds: Double?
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

  /// Whether the SONG section is empty: a line stands in place of a track.
  public var isEmpty: Bool {
    if case .message = self { return true }
    return false
  }

  /// What SONG shows when empty: its line, which the kit draws
  /// as a `MessageLine` under the heading. With a track it is never read, and names
  /// `MenuText.nothingPlaying`, the line it shows when the relay is idle.
  public var whenEmpty: WhenEmpty {
    guard case .message(let text) = self else { return .message(MenuText.nothingPlaying) }
    return .message(text)
  }
}

/// The menu of a configured Monitor: the track, the health rows, and the page's address.
public struct ReadyMenu: Equatable, Sendable {
  /// HEALTH with no rows is left out: an empty HEALTH heading
  /// would say nothing a row would not.
  public static let healthWhenEmpty = WhenEmpty.hide

  /// The top section.
  public let nowPlaying: NowPlayingLine
  /// The health rows, one per tool the settings can ask, in order. One with everything
  /// acknowledged stays in place, drawn quiet.
  public let health: [HealthLine]
  /// The live page, for Open Live Page.
  public let pageURL: URL
  /// The address Copy Live Page Link puts on the pasteboard: the relay's own
  /// first `page` row off loopback from its status answer, which it derives from its
  /// config; before that answer, or without a `page` row, `relay_url` with a loopback host
  /// swapped for the Mac's name (`TabletAddress`). Nil when the relay lists loopback pages
  /// only, bound to this Mac, so no tablet can reach it and the item is disabled.
  public let tabletAddress: String?
  /// The lyrics section under the track, or nil when switched off.
  public let lyrics: LyricsSection?
  /// The Lyrics timing row, or nil unless the track shown has timed lyrics.
  public let lyricsTiming: LyricsTimingRow?
  /// Whether the shown track's lyrics came from the relay's auto-fetch cache (`lyricsmith`).
  public let lyricsCached: Bool

  /// Whether the LYRICS section offers "Wrong lyrics (never search)": only for auto-fetched
  /// cached lyrics that are currently displayed.
  public var offersNeverSearch: Bool {
    guard lyricsCached, let lyrics else { return false }
    switch lyrics {
    case .timed, .untimed: return true
    case .none, .noTrack, .loading: return false
    }
  }

  /// Whether HEALTH offers Acknowledge all: only where it saves a click.
  public var offersAcknowledgeAll: Bool { acknowledgeable > 1 }
  /// How many HEALTH rows it takes.
  public var acknowledgeable: Int { health.filter { $0.control == .acknowledge }.count }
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

  /// The kit's dot over the glyph: attention's orange dot while something needs a look,
  /// else none. The Monitor has no count and no red or gray dot of its own.
  public var barDot: BarDot? { Self.barDot(attention: attention) }

  /// What VoiceOver reads for this model's bar label (`spokenLabel(barLine:attention:)`).
  public var spokenLabel: String {
    Self.spokenLabel(barLine: barLine, attention: attention)
  }

  /// The dot for `attention`: the kit's orange attention dot, or none.
  public static func barDot(attention: Bool) -> BarDot? {
    attention ? .attention : nil
  }

  /// What VoiceOver reads for a bar label showing `barLine`, lit by `attention`: the app's
  /// name, then the song line when there is one, then the kit's words for the dot when it
  /// shows (`BarSpeech.words(for:)`), as every tray speaks it; the name alone when the
  /// glyph shows bare and unlit.
  public static func spokenLabel(barLine: BarLine?, attention: Bool) -> String {
    let dotWords = barDot(attention: attention).map { BarSpeech.words(for: $0) }
    let parts = [barLine?.spokenText, dotWords].compactMap(\.self)
    guard !parts.isEmpty else { return Layout.displayName }
    return "\(Layout.displayName): \(parts.joined(separator: ", "))"
  }

  /// Whether a track is playing now, not paused, stale or idle: the glyph's guitar is
  /// opaque while it is and dimmed otherwise.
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
  /// the Mac's name a tablet reaches it by; no lyrics yet (`addingLyrics` lays them on). A
  /// failure in `acknowledgments` leaves the dot unlit.
  public static func build(
    settings: MonitorSettings, board: HealthBoard, feed: FeedState, now: Double,
    hostName: String, acknowledgments: Acknowledgments = Acknowledgments()
  ) -> MenuModel {
    let ready = ReadyMenu(
      nowPlaying: nowPlaying(
        settings: settings, status: feed.status, latest: feed.latest, now: now),
      health: board.rows.map { HealthLine($0, given: acknowledgments) },
      pageURL: settings.pageURL,
      tabletAddress: tabletAddress(board: board, settings: settings, hostName: hostName),
      lyrics: nil, lyricsTiming: nil, lyricsCached: false)
    return MenuModel(
      attention: board.needsAttention(acknowledgments), content: .ready(ready), barLine: nil)
  }

  /// What Copy Live Page Link copies (`ReadyMenu.tabletAddress`).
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
      durationSeconds: duration,
      progress: duration.flatMap { $0.isFinite && $0 > 0 && elapsed.isFinite ? elapsed / $0 : nil },
      coverURL: coverURL(view, settings: settings))
  }

  /// The cover's address, when the view says the relay has art for its key.
  private static func coverURL(_ view: RelayView, settings: MonitorSettings) -> URL? {
    guard view.art == true, let key = view.key else { return nil }
    return settings.artURL(key: key)
  }
}
