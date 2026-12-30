import Foundation
import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome

// MARK: Settings switches, hot-reload, and global hotkeys

extension MonitorController {
  /// The active settings, or nil when unconfigured.
  public var currentSettings: MonitorSettings? { running?.settings }

  /// Why the app is unconfigured, or nil when configured.
  public var settingsProblem: SettingsProblem? {
    guard case .unconfigured(let problem) = state else { return nil }
    return problem
  }

  /// The status window's sections, one per tool; none without settings.
  public func statusSections() -> [StatusSection] {
    running.map(\.health.board.sections) ?? []
  }

  /// Current floating desktop lyrics strip model, or nil when hidden.
  public func floatingStrip() -> FloatingStripModel? {
    guard let running else { return nil }
    return FloatingStrip.model(
      lyrics: running.lyrics.state, latest: running.feed.latest, now: clock.now,
      enabled: book.current.showFloatingStrip)
  }

  /// Current line's word-timed tokens (with `isCurrent` set), or `[]` when not word-timed.
  public func currentLineWords() -> [FloatingStripWord] {
    guard let running else { return [] }
    return FloatingStrip.model(
      lyrics: running.lyrics.state, latest: running.feed.latest, now: clock.now, enabled: true
    )?.words ?? []
  }

  /// Wire callbacks from the active `Running` state back to this controller.
  func bindRunningCallbacks() {
    guard let running else { return }
    running.health.onChange = { [weak self] in self?.healthChanged() }
    running.health.onLightChange = { [weak self] in self?.onLightChange?($0) }
    running.feed.onChange = { [weak self] in self?.feedChanged() }
    running.lyrics.onChange = { [weak self] in self?.changed() }
    running.lookupPrefs.onChange = { [weak self] in self?.changed() }
  }

  /// Hot-reload the controller with newly saved `settings`, stopping any prior run and
  /// starting health checks and the event stream immediately if already started.
  public func applySettings(_ settings: MonitorSettings) {
    running?.health.stop()
    running?.feed.stop()
    running?.lyrics.stop()
    running?.nudger.stop()
    running?.playerControl.stop()
    running?.lookupPrefs.stop()
    state = .running(
      Running(
        settings: settings,
        health: HealthMonitor(
          settings: settings, runner: runner, clock: clock,
          appleMusicInstalled: appleMusicInstalled,
          spotifyInstalled: spotifyInstalled,
          podcastsInstalled: podcastsInstalled),
        feed: NowPlayingFeed(settings: settings, source: source, clock: clock),
        lyrics: LyricsFeed(settings: settings, fetcher: fetcher),
        nudger: LyricsNudger(settings: settings, poster: poster, tokens: tokens),
        playerControl: PlayerController(settings: settings, poster: poster, tokens: tokens),
        lookupPrefs: LookupPrefsClient(
          settings: settings, fetcher: fetcher, poster: poster, tokens: tokens)))
    bindRunningCallbacks()
    if started {
      running?.health.start()
      running?.feed.start()
    }
    changed()
  }

  /// Execute an ad-hoc CLI command through the controller's command runner seam.
  public func runCommand(
    _ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void
  ) {
    runner.run(command, done: done)
  }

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

  /// Turn the floating desktop lyrics strip on or off.
  public func setShowFloatingStrip(_ value: Bool) {
    book.setShowFloatingStrip(value)
  }

  /// Turn Keep in Dock on or off.
  public func setKeepInDock(_ value: Bool) {
    book.setKeepInDock(value)
  }

  /// Update the Podcasts adapter's transcript mode and persist it when a store is wired.
  /// A failing store write leaves the current mode unchanged and records the error message.
  public func setPodcastTranscriptMode(_ mode: PodcastTranscriptMode) {
    guard mode != podcastTranscriptMode else { return }
    if let store = podcastTranscriptModeStore {
      do {
        try store.write(mode)
      } catch {
        podcastTranscriptModeError =
          "Could not save podcast transcript mode: \(error.localizedDescription)"
        changed()
        return
      }
    }
    podcastTranscriptModeError = nil
    podcastTranscriptMode = mode
    changed()
  }

  /// Optimistic playing state while a play/pause request is in flight, else nil.
  public var pendingPlaying: Bool? { running?.playerControl.pendingPlaying }

  /// Send one playback command (play/pause, previous, next, or seek) through the relay.
  public func sendPlayerCommand(_ command: PlayerCommand) {
    guard let running else { return }
    if command == .playPause {
      running.playerControl.togglePlayPause(currentlyPlaying: menu().playing) { [weak self] in
        self?.changed()
      }
    } else {
      running.playerControl.send(command)
    }
  }

  /// Current opt-in online lookup switches mirrored from the relay.
  public var lookupPrefs: LookupPrefsState {
    running?.lookupPrefs.current ?? .defaults
  }

  /// Refresh opt-in online lookup switches and `lyricsmith` availability from the relay.
  public func refreshLookupPrefs() {
    running?.lookupPrefs.refresh()
  }

  /// Toggle auto-fetching missing lyrics via `lyricsmith` on the live relay.
  public func setAutoFetchLyrics(_ value: Bool) {
    running?.lookupPrefs.update(autoFetchLyrics: value)
  }

  /// Toggle online lookup for uncached artists and albums on the live relay.
  public func setOnlineLookupNotes(_ value: Bool) {
    running?.lookupPrefs.update(onlineLookupNotes: value)
  }

  /// Mark the currently playing track as "never search" for auto-fetched lyrics.
  public func markLyricsNeverSearch() {
    guard let running, let key = running.lyrics.key else { return }
    running.lookupPrefs.markNeverSearch(key: key)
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

  /// Align global hotkey registrations with `started` and the current preference.
  func syncHotkeys() {
    guard started else { return }
    hotkeyManager?.setEnabled(book.current.globalHotkeys)
  }

  /// Dispatch one global hotkey action.
  func handleHotkey(_ action: GlobalHotkeyAction) {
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
