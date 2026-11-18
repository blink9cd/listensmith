import Foundation

/// The Monitor's one stateful piece: the health monitor, the now-playing feed, and the
/// current track's lyrics over the settings; the two lyrics switches; and the menu and
/// status window worked out from them on request.
///
/// Without usable settings it runs nothing and the menu is one explaining row.
@MainActor
public final class MonitorController {
  /// The pieces a configured Monitor runs.
  private struct Running {
    let settings: MonitorSettings
    let health: HealthMonitor
    let feed: NowPlayingFeed
    let lyrics: LyricsFeed
  }

  /// What the controller has: running pieces, or the reason there are none.
  private enum State {
    case running(Running)
    case unconfigured(SettingsProblem)
  }

  /// Called after any change the menu or status window would show.
  public var onChange: (@MainActor () -> Void)?
  /// Called with the new row whenever a health row's light changes, for the live log.
  public var onLightChange: (@MainActor (HealthRow) -> Void)?
  /// Called each time the line timer fires, with how many seconds after its due time it ran,
  /// for the live log: a run loop the system lets doze shows here as seconds.
  public var onLineTimerLate: (@MainActor (Double) -> Void)?

  private let clock: any MonitorClock
  private let state: State
  /// The Mac's name, which the tablet address uses in place of a loopback host.
  private let hostName: String
  /// The two lyrics switches, as stored.
  private let book: PreferencesBook
  /// Whether the lyrics box follows the current line or holds a hand scroll.
  private var follow = ScrollFollow()
  /// The timer redrawing when the current lyric line next changes.
  private var lineTimer: (any Cancellable)?
  /// When the line timer is due, on the clock's seconds.
  private var lineDue: Double = 0
  /// The timer redrawing when the lyrics box snaps back after a hand scroll.
  private var snapTimer: (any Cancellable)?

  /// A controller over `settings`, running commands through `runner`, streaming through
  /// `source`, timed by `clock`, fetching lyrics through `fetcher`, keeping its switches in
  /// `preferences`, on a Mac named `hostName`.
  public init(
    settings: SettingsLoad, runner: any CommandRunner, source: any EventSource,
    clock: any MonitorClock, fetcher: any HTTPFetcher, preferences: any PreferenceStore,
    hostName: String
  ) {
    self.clock = clock
    self.hostName = hostName
    book = PreferencesBook(store: preferences)
    switch settings {
    case .failed(let problem):
      state = .unconfigured(problem)
    case .loaded(let loaded):
      let running = Running(
        settings: loaded, health: HealthMonitor(settings: loaded, runner: runner, clock: clock),
        feed: NowPlayingFeed(settings: loaded, source: source, clock: clock),
        lyrics: LyricsFeed(settings: loaded, fetcher: fetcher))
      state = .running(running)
      running.health.onChange = { [weak self] in self?.changed() }
      running.health.onLightChange = { [weak self] in self?.onLightChange?($0) }
      running.feed.onChange = { [weak self] in self?.feedChanged() }
      running.lyrics.onChange = { [weak self] in self?.changed() }
    }
    book.onChange = { [weak self] in self?.changed() }
  }

  /// The running pieces, when configured.
  private var running: Running? {
    guard case .running(let running) = state else { return nil }
    return running
  }

  /// The two lyrics switches now.
  public var preferences: MonitorPreferences { book.current }

  /// Whether a song's lines are being followed now: a line timer is set, so a line will
  /// change on time. The live layer keeps its timers prompt only while this holds.
  public var followingLyrics: Bool { lineTimer != nil }

  /// Start the health checks and the stream.
  public func start() {
    running?.health.start()
    running?.feed.start()
  }

  /// Stop the checks, the stream, and the lyrics fetch, and both lyrics timers.
  public func stop() {
    running?.health.stop()
    running?.feed.stop()
    running?.lyrics.stop()
    lineTimer?.cancel()
    lineTimer = nil
    snapTimer?.cancel()
    snapTimer = nil
  }

  /// The menu opened: ask every tool afresh.
  public func menuOpened() {
    running?.health.refresh()
  }

  /// The status window's Refresh: ask every tool afresh.
  public func refreshHealth() {
    running?.health.refresh()
  }

  /// Turn the menu-bar lyric line on or off.
  public func setShowBarLine(_ value: Bool) {
    book.setShowBarLine(value)
  }

  /// Turn the menu lyrics section on or off.
  public func setShowMenuLyrics(_ value: Bool) {
    book.setShowMenuLyrics(value)
  }

  /// The user scrolled the lyrics box by hand: hold it there, and redraw once the wait
  /// after this, the latest, scroll is over, so the box follows again.
  public func lyricsHandScrolled() {
    follow.handScrolled(at: clock.now)
    snapTimer?.cancel()
    snapTimer = clock.once(after: ScrollFollow.snapBackSeconds) { [weak self] in
      self?.onChange?()
    }
  }

  /// What the menu shows now.
  public func menu() -> MenuModel {
    switch state {
    case .unconfigured(let problem):
      return MenuModel.unconfigured(problem)
    case .running(let running):
      let now = clock.now
      return MenuModel.build(
        settings: running.settings, board: running.health.board, feed: running.feed.state,
        now: now, hostName: hostName
      ).addingLyrics(
        running.lyrics.state, preferences: book.current,
        following: follow.isFollowing(at: now), latest: running.feed.latest, now: now)
    }
  }

  /// The status window's sections, one per tool; none without settings.
  public func statusSections() -> [StatusSection] {
    running.map(\.health.board.sections) ?? []
  }

  /// The stream changed: follow the shown track's lyrics, the box following afresh on a
  /// new track, then redraw.
  private func feedChanged() {
    // Only a configured controller has a feed to hear from, so `running` is set here.
    let key = MenuModel.shownTrack(running?.feed.latest)?.view.key
    if key != running?.lyrics.key {
      follow.reset()
      snapTimer?.cancel()
      snapTimer = nil
    }
    running?.lyrics.follow(key: key)
    changed()
  }

  /// Something the menu shows changed: time the next lyric line afresh, then redraw.
  private func changed() {
    scheduleLineTimer()
    onChange?()
  }

  /// Cancel the line timer, then start one for the next stamp when the track plays at a
  /// forward rate, its lyrics are timed, and either switch would show the line.
  private func scheduleLineTimer() {
    lineTimer?.cancel()
    lineTimer = nil
    guard let delay = nextLineDelay() else { return }
    lineDue = clock.now + delay
    lineTimer = clock.once(after: delay) { [weak self] in self?.lineTimerFired() }
  }

  /// The line timer fired: report how late, then redraw and set the next one.
  private func lineTimerFired() {
    onLineTimerLate?(clock.now - lineDue)
    changed()
  }

  /// The seconds until the current lyric line next changes, or nil when it cannot: no
  /// configured feed, nothing playing, untimed or unknown lyrics, both switches off, a
  /// rate that is not forward, or no stamp left before the track's end.
  private func nextLineDelay() -> Double? {
    let prefs = book.current
    guard prefs.showBarLine || prefs.showMenuLyrics, let running,
      let latest = running.feed.latest, latest.view.state == .playing,
      case .loaded(.timed(let lines)) = running.lyrics.state
    else { return nil }
    let rate = latest.view.rate ?? 1
    guard rate > 0 else { return nil }
    let position = latest.position(at: clock.now)
    guard
      let next = LyricsTiming.nextChangeMs(
        LyricsTiming.stamps(lines), afterMilliseconds: LyricsTiming.milliseconds(position))
    else { return nil }
    let nextSeconds = next / LyricsTiming.millisecondsPerSecond
    // The position stops at the track's end, so a later stamp is never reached.
    if let duration = latest.view.track?.durationSeconds, nextSeconds > duration { return nil }
    return (nextSeconds - position) / rate
  }
}
