import Foundation

// The menu's two lyrics outputs, worked out from the track shown and its lyrics: the line
// beside the menu-bar glyph and the section under the track.
extension MenuModel {
  /// This menu with `lyrics` laid on as the switches in `preferences` allow: the section
  /// under the track, its box `following` the current line or not, and the bar's line, both
  /// for the track in `latest` at `now`; and the Lyrics timing row showing the saved nudge
  /// `offsetMs`, whatever the switches, while that track's lyrics are timed. Everything else
  /// stays as built; the unconfigured menu has none of them.
  public func addingLyrics(
    _ lyrics: LyricsState, preferences: MonitorPreferences, following: Bool,
    latest: ArrivedView?, now: Double, offsetMs: Int = 0
  ) -> MenuModel {
    guard case .ready(let ready) = content else { return self }
    let shown = Self.shownTrack(latest)
    let withSection = ReadyMenu(
      nowPlaying: ready.nowPlaying, health: ready.health,
      pageURL: ready.pageURL,
      tabletAddress: ready.tabletAddress,
      lyrics: preferences.showMenuLyrics
        ? Self.lyricsSection(lyrics, shown: shown, now: now, following: following) : nil,
      lyricsTiming: preferences.showLyricsTiming
        ? Self.timingRow(lyrics, shown: shown, offsetMs: offsetMs) : nil,
      lyricsCached: shown?.view.lyricsCached ?? false)
    return MenuModel(
      attention: attention, content: .ready(withSection),
      barLine: preferences.showBarLine ? Self.barLine(lyrics, shown: shown, now: now) : nil)
  }

  /// The Lyrics timing row for the `shown` track showing `offsetMs`, or nil with no track
  /// or lyrics that are not timed: only timed lyrics can be nudged.
  static func timingRow(_ lyrics: LyricsState, shown: ArrivedView?, offsetMs: Int)
    -> LyricsTimingRow?
  {
    guard shown != nil, case .loaded(.timed) = lyrics else { return nil }
    return LyricsTimingRow(offsetText: NudgeText.format(offsetMs))
  }

  /// `latest` when it names a track that is not idle, the one the top of the menu shows;
  /// else nil.
  static func shownTrack(_ latest: ArrivedView?) -> ArrivedView? {
    guard let latest, latest.view.state != .idle, latest.view.track != nil else { return nil }
    return latest
  }

  /// The section for `lyrics` under the `shown` track at `now`: a note with no track, and
  /// loading while the lyrics are unknown, so the LYRICS header never drops out.
  static func lyricsSection(
    _ lyrics: LyricsState, shown: ArrivedView?, now: Double, following: Bool
  ) -> LyricsSection {
    guard let shown else { return .noTrack(note: MenuText.nothingPlaying) }
    guard case .loaded(let doc) = lyrics else { return .loading }
    switch doc {
    case .timed(let lines):
      let current = LyricsTiming.boxCurrent(
        lines, atMilliseconds: LyricsTiming.milliseconds(shown.position(at: now)),
        ended: shown.view.ended)
      return .timed(lines: LyricsTiming.boxRows(lines), current: current, following: following)
    // Untimed lyrics and no lyrics have no timing, so their one mark row follows the relay's
    // `ended` alone, whatever the position.
    case .untimed(let text):
      return .untimed(note: MenuText.untimedNote, text: text, mark: endMark(shown))
    case .none:
      return .none(note: MenuText.noLyricsNote, mark: endMark(shown))
    }
  }

  /// The mark row of lyrics without timing for the `shown` track: the end mark once the relay
  /// says ended, else the gap mark.
  static func endMark(_ shown: ArrivedView) -> LyricMark {
    shown.view.ended ? .end : .gap
  }

  /// The bar's line for `lyrics` and the `shown` track at `now`: only for timed lyrics,
  /// paused (and so dimmed) unless the track is playing, and the end mark once the relay
  /// says the track ended. Untimed, none, unknown, and no track give nil, so the glyph shows
  /// alone, ended or not.
  static func barLine(_ lyrics: LyricsState, shown: ArrivedView?, now: Double) -> BarLine? {
    guard let shown, case .loaded(.timed(let lines)) = lyrics else { return nil }
    let position = LyricsTiming.milliseconds(shown.position(at: now))
    return BarLine(
      state: shown.view.state == .playing ? .playing : .paused,
      content: LyricsTiming.barContent(
        lines, atMilliseconds: position, ended: shown.view.ended))
  }
}
