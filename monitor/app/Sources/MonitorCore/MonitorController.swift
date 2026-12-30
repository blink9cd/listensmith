import Foundation

import protocol MenubarKitCore.AcknowledgmentStore
import struct MenubarKitCore.Acknowledgments
import protocol MenubarKitCore.Cancellable
import struct MenubarKitCore.Command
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
  struct Running {
    let settings: MonitorSettings
    let health: HealthMonitor
    let feed: NowPlayingFeed
    let lyrics: LyricsFeed
    let nudger: LyricsNudger
    let playerControl: PlayerController
    let lookupPrefs: LookupPrefsClient
  }

  /// What the controller has: running pieces, or the reason there are none.
  enum State {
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

  let runner: any CommandRunner
  let source: any EventSource
  let clock: any MenubarClock
  let fetcher: any HTTPFetcher
  let poster: any HTTPPoster
  let tokens: any TokenReader
  var state: State
  /// The Mac's name, which the tablet address uses in place of a loopback host.
  private let hostName: String
  /// The user whose launchd domain Start at login reads.
  private let uid: UInt32
  /// Ends the app once Start at login switches off.
  private let quit: (@MainActor () -> Void)?
  /// Probes whether the optional Apple Music adapter is installed on this Mac.
  let appleMusicInstalled: @MainActor () -> Bool
  /// Probes whether the optional Spotify adapter is installed on this Mac.
  let spotifyInstalled: @MainActor () -> Bool
  /// Probes whether the optional Podcasts adapter is installed on this Mac.
  let podcastsInstalled: @MainActor () -> Bool
  /// Backing store for the Podcasts adapter's transcript mode (`podcasts.json`), if wired.
  let podcastTranscriptModeStore: (any PodcastTranscriptModeStoring)?
  /// Current transcript mode for the Podcasts adapter (`Line`, `Word`, or `Off`).
  public internal(set) var podcastTranscriptMode: PodcastTranscriptMode
  /// The last failed podcast transcript mode write's error line, until the next success.
  public internal(set) var podcastTranscriptModeError: String?
  /// The Settings switches, as stored.
  let book: PreferencesBook
  /// Registers and unregisters the five global hotkeys when a registrar is provided.
  var hotkeyManager: GlobalHotkeyManager?
  /// Whether `start()` has been called and `stop()` has not yet been called.
  var started = false
  /// Whether Start at login shows on, from launchd's overrides as last read.
  public private(set) var loginOn = true
  /// Whether a Start at login command, or the read-back after it, is running.
  public private(set) var loginPending = false
  /// The last failed Start at login's line, until the next try.
  public private(set) var loginFailure: String?
  /// The health failures the user has seen and has nothing to do about.
  public private(set) var acknowledgments: Acknowledgments
  /// Keeps them between launches.
  private let acknowledgmentStore: any AcknowledgmentStore
  /// Whether the lyrics box follows the current line or holds a hand scroll.
  var follow = ScrollFollow()
  /// The timer redrawing when the current lyric line next changes.
  private var lineTimer: (any Cancellable)?
  /// When the line timer is due, on the clock's seconds.
  private var lineDue: Double = 0
  /// The timer redrawing when the lyrics box snaps back after a hand scroll.
  var snapTimer: (any Cancellable)?

  /// A controller over `settings`, running commands through `runner`, streaming through
  /// `source`, timed by `clock`, fetching lyrics through `fetcher`, saving a lyrics nudge
  /// through `poster` with the token `tokens` reads, keeping its switches in `preferences`,
  /// and what was acknowledged in `acknowledgmentStore`, on a Mac named `hostName`.
  public init(
    settings: SettingsLoad, runner: any CommandRunner, source: any EventSource,
    clock: any MenubarClock, fetcher: any HTTPFetcher, poster: any HTTPPoster,
    tokens: any TokenReader, preferences: any PreferenceStore,
    acknowledgmentStore: any AcknowledgmentStore, hostName: String,
    uid: UInt32 = 0, quit: (@MainActor () -> Void)? = nil,
    hotkeys: (any GlobalHotkeyRegistrar)? = nil,
    appleMusicInstalled: @escaping @MainActor () -> Bool = { false },
    spotifyInstalled: @escaping @MainActor () -> Bool = { false },
    podcastsInstalled: @escaping @MainActor () -> Bool = { false },
    podcastTranscriptModeStore: (any PodcastTranscriptModeStoring)? = nil
  ) {
    self.acknowledgmentStore = acknowledgmentStore
    acknowledgments = acknowledgmentStore.load()
    self.runner = runner
    self.source = source
    self.clock = clock
    self.fetcher = fetcher
    self.poster = poster
    self.tokens = tokens
    self.hostName = hostName
    self.uid = uid
    self.quit = quit
    self.appleMusicInstalled = appleMusicInstalled
    self.spotifyInstalled = spotifyInstalled
    self.podcastsInstalled = podcastsInstalled
    self.podcastTranscriptModeStore = podcastTranscriptModeStore
    podcastTranscriptMode = podcastTranscriptModeStore?.read() ?? .lines
    book = PreferencesBook(store: preferences)
    switch settings {
    case .failed(let problem):
      state = .unconfigured(problem)
    case .loaded(let loaded):
      state = .running(
        Running(
          settings: loaded,
          health: HealthMonitor(
            settings: loaded, runner: runner, clock: clock,
            appleMusicInstalled: appleMusicInstalled,
            spotifyInstalled: spotifyInstalled,
            podcastsInstalled: podcastsInstalled),
          feed: NowPlayingFeed(settings: loaded, source: source, clock: clock),
          lyrics: LyricsFeed(settings: loaded, fetcher: fetcher),
          nudger: LyricsNudger(settings: loaded, poster: poster, tokens: tokens),
          playerControl: PlayerController(settings: loaded, poster: poster, tokens: tokens),
          lookupPrefs: LookupPrefsClient(
            settings: loaded, fetcher: fetcher, poster: poster, tokens: tokens)))
    }
    bindRunningCallbacks()
    book.onChange = { [weak self] in self?.changed() }
    if let hotkeys {
      hotkeyManager = GlobalHotkeyManager(registrar: hotkeys) { [weak self] action in
        self?.handleHotkey(action)
      }
    }
  }

  /// The running pieces, when configured.
  var running: Running? {
    guard case .running(let running) = state else { return nil }
    return running
  }

  /// Whether Start at login can run: the settings name the dispatcher and interpreter.
  public var canToggleLogin: Bool { running != nil }

  /// Whether the optional Podcasts adapter is installed on this Mac.
  public var isPodcastsInstalled: Bool { podcastsInstalled() }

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
    running?.playerControl.stop()
    running?.lookupPrefs.stop()
    lineTimer?.cancel()
    lineTimer = nil
    snapTimer?.cancel()
    snapTimer = nil
  }

  /// The menu opened: ask every tool afresh, read launchd's overrides, and refresh
  /// `podcastTranscriptMode` from disk.
  public func menuOpened() {
    running?.health.refresh()
    refreshLogin()
    if let store = podcastTranscriptModeStore {
      switch store.readResult() {
      case .success(let latest):
        if latest != podcastTranscriptMode || podcastTranscriptModeError != nil {
          podcastTranscriptMode = latest
          podcastTranscriptModeError = nil
          onChange?()
        }
      case .failure:
        break
      }
    }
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

  /// What the menu shows now.
  public func menu() -> MenuModel {
    switch state {
    case .unconfigured(let problem):
      return MenuModel.unconfigured(problem)
    case .running(let running):
      let now = clock.now
      return MenuModel.build(
        settings: running.settings, board: running.health.board, feed: running.feed.state,
        now: now, hostName: hostName, acknowledgments: acknowledgments
      ).addingLyrics(
        running.lyrics.state, preferences: book.current,
        following: follow.isFollowing(at: now), latest: running.feed.latest, now: now,
        offsetMs: running.lyrics.offsetMs)
    }
  }

  /// Make `change` to the acknowledgments, and keep the result when it differs.
  func keepAcknowledgments(_ change: (inout Acknowledgments) -> Void) {
    acknowledgmentStore.update(&acknowledgments, change)
  }

  /// The stream changed: follow the shown track's lyrics, the box following afresh on a
  /// new track, then redraw.
  func feedChanged() {
    running?.playerControl.reconcilePendingPlaying(
      livePlaying: running?.feed.latest.map { $0.view.state == .playing })
    // Only a configured controller has a feed to hear from, so `running` is set here.
    let shown = MenuModel.shownTrack(running?.feed.latest)?.view
    let key = shown?.key
    if key != running?.lyrics.key {
      follow.reset()
      snapTimer?.cancel()
      snapTimer = nil
    }
    // A changed nudge, auto-fetch cache state, or supplement revision refetches lyrics.
    running?.lyrics.follow(
      key: key, offsetMs: shown?.lyricsOffsetMs ?? 0, lyricsCached: shown?.lyricsCached ?? false,
      lyricsRev: shown?.lyricsRev ?? 0)
    changed()
  }

  /// Something the menu shows changed: time the next lyric line afresh, then redraw.
  func changed() {
    scheduleLineTimer()
    onChange?()
  }
}

extension MonitorController {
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
    guard prefs.showBarLine || prefs.showMenuLyrics || prefs.showFloatingStrip, let running,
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
