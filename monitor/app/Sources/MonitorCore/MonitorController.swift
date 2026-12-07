import Foundation
import protocol MenubarKitCore.Cancellable
import enum MenubarKitCore.CommandOutcome
import protocol MenubarKitCore.CommandRunner
import enum MenubarKitCore.LaunchdOverrides
import enum MenubarKitCore.LoginToggle
import protocol MenubarKitCore.MenubarClock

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
    let nudger: LyricsNudger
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
  /// Called when the Open Live Page global hotkey fires with the configured page URL.
  public var onOpenPage: (@MainActor (URL) -> Void)?

  private let runner: any CommandRunner
  private let clock: any MenubarClock
  private let state: State
  /// The Mac's name, which the tablet address uses in place of a loopback host.
  private let hostName: String
  /// The user whose launchd domain Start at login reads.
  private let uid: UInt32
  /// Ends the app once Start at login switches off.
  private let quit: (@MainActor () -> Void)?
  /// The Settings switches, as stored.
  private let book: PreferencesBook
  /// Registers and unregisters the five global hotkeys when a registrar is provided.
  private var hotkeyManager: GlobalHotkeyManager?
  /// Whether `start()` has been called and `stop()` has not yet been called.
  private var started = false
  /// Whether Start at login shows on, from launchd's overrides as last read.
  public private(set) var loginOn = true
  /// Whether a Start at login command, or the read-back after it, is running.
  public private(set) var loginPending = false
  /// The last failed Start at login's line, until the next try.
  public private(set) var loginFailure: String?
  /// Whether the lyrics box follows the current line or holds a hand scroll.
  private var follow = ScrollFollow()
  /// The timer redrawing when the current lyric line next changes.
  private var lineTimer: (any Cancellable)?
  /// When the line timer is due, on the clock's seconds.
  private var lineDue: Double = 0
  /// The timer redrawing when the lyrics box snaps back after a hand scroll.
  private var snapTimer: (any Cancellable)?

  /// A controller over `settings`, running commands through `runner`, streaming through
  /// `source`, timed by `clock`, fetching lyrics through `fetcher`, saving a lyrics nudge
  /// through `poster` with the token `tokens` reads, keeping its switches in `preferences`,
  /// on a Mac named `hostName`.
  public init(
    settings: SettingsLoad, runner: any CommandRunner, source: any EventSource,
    clock: any MenubarClock, fetcher: any HTTPFetcher, poster: any HTTPPoster,
    tokens: any TokenReader, preferences: any PreferenceStore, hostName: String,
    uid: UInt32 = 0, quit: (@MainActor () -> Void)? = nil,
    hotkeys: (any GlobalHotkeyRegistrar)? = nil
  ) {
    self.runner = runner
    self.clock = clock
    self.hostName = hostName
    self.uid = uid
    self.quit = quit
    book = PreferencesBook(store: preferences)
    switch settings {
    case .failed(let problem):
      state = .unconfigured(problem)
    case .loaded(let loaded):
      let running = Running(
        settings: loaded, health: HealthMonitor(settings: loaded, runner: runner, clock: clock),
        feed: NowPlayingFeed(settings: loaded, source: source, clock: clock),
        lyrics: LyricsFeed(settings: loaded, fetcher: fetcher),
        nudger: LyricsNudger(settings: loaded, poster: poster, tokens: tokens))
      state = .running(running)
      running.health.onChange = { [weak self] in self?.changed() }
      running.health.onLightChange = { [weak self] in self?.onLightChange?($0) }
      running.feed.onChange = { [weak self] in self?.feedChanged() }
      running.lyrics.onChange = { [weak self] in self?.changed() }
    }
    book.onChange = { [weak self] in self?.changed() }
    if let hotkeys {
      hotkeyManager = GlobalHotkeyManager(registrar: hotkeys) { [weak self] action in
        self?.handleHotkey(action)
      }
    }
  }

  /// The running pieces, when configured.
  private var running: Running? {
    guard case .running(let running) = state else { return nil }
    return running
  }

  /// Whether Start at login can run: the settings name the dispatcher and interpreter.
  public var canToggleLogin: Bool { running != nil }

  /// The two lyrics switches now.
  public var preferences: MonitorPreferences { book.current }

  /// Whether a song's lines are being followed now: a line timer is set, so a line will
  /// change on time. The live layer keeps its timers prompt only while this holds.
  public var followingLyrics: Bool { lineTimer != nil }

  /// Start the health checks, the stream, global hotkeys, and the initial Start at login check.
  public func start() {
    started = true
    running?.health.start()
    running?.feed.start()
    refreshLogin()
    syncHotkeys()
  }

  /// Stop the checks, the stream, the lyrics fetch, global hotkeys, and both lyrics timers.
  public func stop() {
    started = false
    hotkeyManager?.unregisterAll()
    running?.health.stop()
    running?.feed.stop()
    running?.lyrics.stop()
    running?.nudger.stop()
    lineTimer?.cancel()
    lineTimer = nil
    snapTimer?.cancel()
    snapTimer = nil
  }

  /// The menu opened: ask every tool afresh and read launchd's overrides.
  public func menuOpened() {
    running?.health.refresh()
    refreshLogin()
  }

  /// The status window's Refresh: ask every tool afresh.
  public func refreshHealth() {
    running?.health.refresh()
  }

  /// Flip Start at login; switching it off quits the app once the command has succeeded.
  public func toggleLogin() {
    guard let running, !loginPending else { return }
    let target = !loginOn
    loginPending = true
    loginFailure = nil
    onChange?()
    runner.run(LoginSwitchCommands.command(running.settings, turnOn: target)) {
      [weak self] outcome in
      self?.finishLoginToggle(outcome, turningOn: target)
    }
  }

  /// Read launchd's overrides, then run `finished`. A failed read keeps the last position.
  private func refreshLogin(then finished: (@MainActor () -> Void)? = nil) {
    runner.run(LaunchdOverrides.command(uid: uid)) { [weak self] outcome in
      self?.applyLoginRefresh(outcome, then: finished)
    }
  }

  /// Apply one `launchctl print-disabled` outcome, then run `finished`.
  private func applyLoginRefresh(
    _ outcome: CommandOutcome, then finished: (@MainActor () -> Void)?
  ) {
    if case .exited(code: 0, output: let output, errorTail: _) = outcome {
      let next = LaunchdOverrides.isOn(Layout.launchdLabel, in: LaunchdOverrides.parse(output))
      if next != loginOn {
        loginOn = next
        onChange?()
      }
    }
    finished?()
  }

  /// Record the switch command's outcome, quit if turning off succeeded, and read launchd
  /// back before clearing `loginPending`.
  private func finishLoginToggle(_ outcome: CommandOutcome, turningOn target: Bool) {
    if let failure = LoginSwitchCommands.failure(for: outcome) {
      loginFailure = failure
    } else if LoginToggle.quitsAfter(turningOn: target) {
      quit?()
    }
    refreshLogin { [weak self] in self?.clearLoginPending() }
  }

  /// End the pending state after the post-toggle read-back finishes.
  private func clearLoginPending() {
    loginPending = false
    onChange?()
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

  /// A click on the Lyrics timing row: post `step` for the track shown, when its lyrics are
  /// timed. After the relay saves it, show the new nudge and fetch the lyrics afresh; a
  /// failure leaves the lyrics and the nudge as they are, with nothing louder than the
  /// health row.
  public func nudgeLyrics(_ step: NudgeStep) {
    guard let running, let key = running.lyrics.key,
      case .loaded(.timed) = running.lyrics.state
    else { return }
    running.nudger.send(step, key: key) { [weak self] outcome in
      guard case .saved(let milliseconds) = outcome else { return }
      self?.nudgeSaved(milliseconds, forKey: key)
    }
  }

  /// The relay saved `milliseconds` as `key`'s nudge: the feed refetches if it still
  /// follows that key, and the row redraws.
  private func nudgeSaved(_ milliseconds: Int, forKey key: String) {
    running?.lyrics.saved(offsetMs: milliseconds, forKey: key)
    changed()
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
        following: follow.isFollowing(at: now), latest: running.feed.latest, now: now,
        offsetMs: running.lyrics.offsetMs)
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
    let shown = MenuModel.shownTrack(running?.feed.latest)?.view
    let key = shown?.key
    if key != running?.lyrics.key {
      follow.reset()
      snapTimer?.cancel()
      snapTimer = nil
    }
    // A changed nudge for the same track refetches its lyrics, as the relay now shifts them.
    running?.lyrics.follow(key: key, offsetMs: shown?.lyricsOffsetMs ?? 0)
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
  /// configured feed, nothing playing, the track ended, untimed or unknown lyrics, both
  /// switches off, a rate that is not forward, or no stamp left before the track's end.
  /// The end mark itself needs no timer: the relay sends a new view when `ended` flips, and
  /// every view redraws.
  private func nextLineDelay() -> Double? {
    let prefs = book.current
    guard prefs.showBarLine || prefs.showMenuLyrics, let running,
      let latest = running.feed.latest, latest.view.state == .playing, !latest.view.ended,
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

// MARK: Settings switches and global hotkeys

extension MonitorController {
  /// Turn the menu-bar lyric line on or off.
  public func setShowBarLine(_ value: Bool) {
    book.setShowBarLine(value)
  }

  /// Turn the menu lyrics section on or off.
  public func setShowMenuLyrics(_ value: Bool) {
    book.setShowMenuLyrics(value)
  }

  /// Turn the menu lyrics timing controls row on or off.
  public func setShowLyricsTiming(_ value: Bool) {
    book.setShowLyricsTiming(value)
  }

  /// Turn system-wide keyboard shortcuts on or off, registering or unregistering them while
  /// the controller is started.
  public func setGlobalHotkeys(_ value: Bool) {
    book.setGlobalHotkeys(value)
    syncHotkeys()
  }

  /// Align global hotkey registrations with `started` and the current preference.
  private func syncHotkeys() {
    guard started else { return }
    hotkeyManager?.setEnabled(book.current.globalHotkeys)
  }

  /// Dispatch one global hotkey action.
  private func handleHotkey(_ action: GlobalHotkeyAction) {
    switch action {
    case .lyricsEarlier:
      nudgeLyrics(.earlier)
    case .lyricsLater:
      nudgeLyrics(.later)
    case .lyricsReset:
      nudgeLyrics(.reset)
    case .toggleBarLine:
      setShowBarLine(!book.current.showBarLine)
    case .openLivePage:
      guard let running else { return }
      onOpenPage?(running.settings.pageURL)
    }
  }
}
