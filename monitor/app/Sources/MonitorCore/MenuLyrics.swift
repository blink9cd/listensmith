import Foundation

// The menu's two lyrics outputs, worked out from the track shown and its lyrics: the line
// beside the menu-bar glyph and the section under the track.
extension MenuModel {
  /// This menu with `lyrics` laid on as the switches in `preferences` allow: the section
  /// under the track, its box `following` the current line or not, and the bar's line, both
  /// for the track in `latest` at `now`. Everything else stays as built; the unconfigured
  /// menu has neither.
  public func addingLyrics(
    _ lyrics: LyricsState, preferences: MonitorPreferences, following: Bool,
    latest: ArrivedView?, now: Double
  ) -> MenuModel {
    guard case .ready(let ready) = content else { return self }
    let shown = Self.shownTrack(latest)
    let withSection = ReadyMenu(
      nowPlaying: ready.nowPlaying, health: ready.health, pageURL: ready.pageURL,
      tabletAddress: ready.tabletAddress,
      lyrics: preferences.showMenuLyrics
        ? Self.lyricsSection(lyrics, shown: shown, now: now, following: following) : nil)
    return MenuModel(
      attention: attention, content: .ready(withSection),
      barLine: preferences.showBarLine ? Self.barLine(lyrics, shown: shown, now: now) : nil)
  }

  /// `latest` when it names a track that is not idle, the one the top of the menu shows;
  /// else nil.
  static func shownTrack(_ latest: ArrivedView?) -> ArrivedView? {
    guard let latest, latest.view.state != .idle, latest.view.track != nil else { return nil }
    return latest
  }

  /// The section for `lyrics` under the `shown` track at `now`, or nil with no track or
  /// while the lyrics are unknown.
  static func lyricsSection(
    _ lyrics: LyricsState, shown: ArrivedView?, now: Double, following: Bool
  ) -> LyricsSection? {
    guard let shown, case .loaded(let doc) = lyrics else { return nil }
    switch doc {
    case .timed(let lines):
      let index = LyricsTiming.currentIndex(
        LyricsTiming.stamps(lines),
        atMilliseconds: LyricsTiming.milliseconds(shown.position(at: now)))
      return .timed(
        lines: LyricsTiming.boxRows(lines), current: index >= 0 ? index : nil,
        following: following)
    case .untimed(let text):
      return .untimed(note: MenuText.untimedNote, text: text)
    case .none:
      return .none(note: MenuText.noLyricsNote)
    }
  }

  /// The bar's line for `lyrics` and the `shown` track at `now`: only for timed lyrics,
  /// paused (and so dimmed) unless the track is playing. Untimed, none, unknown, and no
  /// track give nil, so the glyph shows alone.
  static func barLine(_ lyrics: LyricsState, shown: ArrivedView?, now: Double) -> BarLine? {
    guard let shown, case .loaded(.timed(let lines)) = lyrics else { return nil }
    let position = LyricsTiming.milliseconds(shown.position(at: now))
    return BarLine(
      state: shown.view.state == .playing ? .playing : .paused,
      content: LyricsTiming.barContent(lines, atMilliseconds: position))
  }
}
