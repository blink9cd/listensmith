// The SwiftUI side's handle on the tested controller, and the menu's actions.
//
// Excluded from coverage as a real-host seam: it wires the live seams together and calls
// AppKit. What the menu shows is MonitorCore's `MenuModel`, tested there.
import AppKit
import Foundation
import MonitorCore
import SystemConfiguration
import os

import enum MenubarKitViews.MenuActions
import class MenubarKitViews.ProcessCommandRunner
import class MenubarKitViews.RunLoopClock

/// The controller, observed: each change bumps `revision`, which redraws every view.
@MainActor
public final class AppState: ObservableObject {
  /// Bumped on every change the controller reports.
  @Published public private(set) var revision = 0
  /// The tested controller everything is drawn from.
  public let controller: MonitorController
  /// Absolute path of `settings.json` for Setup & Doctor.
  public let settingsPath: String
  /// Installed bundle URL for `Listensmith Apple Music.app` (used by Finder reveal buttons).
  public let appleMusicAppBundle: URL
  /// Installed bundle URL for `Listensmith Podcasts.app` (used by Finder reveal buttons).
  public let podcastsAppBundle: URL
  /// File prober seam for Setup & Doctor preflight checks.
  public let fileProber: any FileProber
  /// Atomic settings writer seam for Setup & Doctor.
  public let settingsWriter: any SettingsWriter

  /// State over `controller`, redrawing on each change it reports.
  public init(
    controller: MonitorController,
    settingsPath: String = MonitorPaths(home: FileManager.default.homeDirectoryForCurrentUser)
      .settingsFile.path,
    appleMusicAppBundle: URL = MonitorPaths(home: FileManager.default.homeDirectoryForCurrentUser)
      .appleMusicApp,
    podcastsAppBundle: URL = MonitorPaths(home: FileManager.default.homeDirectoryForCurrentUser)
      .podcastsAppBundle,
    fileProber: any FileProber = LocalFileProber(),
    settingsWriter: (any SettingsWriter)? = nil
  ) {
    self.controller = controller
    self.settingsPath = settingsPath
    self.appleMusicAppBundle = appleMusicAppBundle
    self.podcastsAppBundle = podcastsAppBundle
    self.fileProber = fileProber
    self.settingsWriter =
      settingsWriter ?? SettingsFileStore(fileURL: URL(fileURLWithPath: settingsPath))
    controller.onChange = { [weak self, unowned controller] in
      self?.revision += 1
      self?.keepTimersPrompt(controller.followingLyrics)
      DockWindowCoordinator.shared.setKeepInDock(controller.preferences.keepInDock)
      if let self { self.floatingStrip.sync(state: self) }
    }
    // How late each lyric-line timer ran, so a late menu-bar line can be measured afterward:
    // `/usr/bin/log show --info --predicate 'subsystem == "local.listensmith.monitor" && category == "lyrics"'`.
    controller.onLineTimerLate = { late in
      Self.lyricsLog.info(
        "line timer fired \(late, format: .fixed(precision: 3), privacy: .public) s late")
    }
    // Each light change goes to the Mac's own log, so a dot that came and went can be
    // read back afterward: `/usr/bin/log show --predicate 'subsystem == "local.listensmith.monitor"'`.
    controller.onLightChange = { row in
      let light = String(describing: row.light)
      Self.healthLog.notice(
        "\(row.tool.rawValue, privacy: .public): \(light, privacy: .public), \(row.detail, privacy: .public)"
      )
    }
  }

  /// The log every light change is written to.
  private static let healthLog = Logger(subsystem: "local.listensmith.monitor", category: "health")
  /// The log each lyric-line timer's lateness is written to.
  private static let lyricsLog = Logger(subsystem: "local.listensmith.monitor", category: "lyrics")
  /// Why the timers are kept prompt, as the system's activity list shows it.
  private static let promptReason = "Following the playing song's lyric lines"

  /// The activity keeping App Nap off while a song's lines are followed, else nil.
  private var promptActivity: NSObjectProtocol?
  /// The floating desktop lyrics strip controller.
  private let floatingStrip = FloatingLyricsWindowController()

  /// Hold or release the activity that keeps the timers prompt. With no window on screen,
  /// macOS naps a menu-bar app and lets its timers run seconds late, so the menu-bar line
  /// lagged the music; the activity is held only while lines are followed, so the app
  /// naps as before the rest of the time. Idle sleep stays allowed.
  private func keepTimersPrompt(_ needed: Bool) {
    if needed, promptActivity == nil {
      promptActivity = ProcessInfo.processInfo.beginActivity(
        options: [.userInitiatedAllowingIdleSystemSleep, .latencyCritical],
        reason: Self.promptReason)
    } else if !needed, let activity = promptActivity {
      ProcessInfo.processInfo.endActivity(activity)
      promptActivity = nil
    }
  }

  /// The live state: the settings under the user's home, over real processes, the relay's
  /// stream and lyrics, its nudge route with the store's token, the app's own defaults,
  /// Carbon global hotkeys, and the run loop, already started.
  public static func live() -> AppState {
    let home = FileManager.default.homeDirectoryForCurrentUser
    let paths = MonitorPaths(home: home)
    let controller = MonitorController(
      settings: SettingsLoad.read(from: paths.settingsFile), runner: ProcessCommandRunner(),
      source: URLSessionEventSource(), clock: RunLoopClock(), fetcher: URLSessionFetcher(),
      poster: URLSessionPoster(), tokens: TokenFileReader(file: paths.tokenFile),
      preferences: UserDefaultsPreferenceStore(),
      acknowledgmentStore: FileAcknowledgmentStore(
        fileURL: FileAcknowledgmentStore.defaultURL(home: home), legacyDefaults: .standard),
      hostName: localHostName(), uid: getuid(), quit: { MenuActions.quit() },
      hotkeys: CarbonHotkeyRegistrar(),
      appleMusicInstalled: {
        FileManager.default.fileExists(atPath: paths.appleMusicPlist.path)
      },
      spotifyInstalled: {
        FileManager.default.fileExists(atPath: paths.spotifyPlist.path)
      },
      podcastsInstalled: {
        FileManager.default.fileExists(atPath: paths.podcastsPlist.path)
      },
      podcastTranscriptModeStore: PodcastsConfigTranscriptModeStore())
    controller.onOpenPage = { PageActions.openPage($0) }
    let state = AppState(
      controller: controller,
      settingsPath: paths.settingsFile.path,
      appleMusicAppBundle: paths.appleMusicApp,
      podcastsAppBundle: paths.podcastsAppBundle,
      fileProber: LocalFileProber(),
      settingsWriter: SettingsFileStore(fileURL: paths.settingsFile))
    MonitorAppDelegate.sharedState = state
    controller.start()
    return state
  }

  /// The Mac's Bonjour name (`<name>.local`), which a tablet on the same network can
  /// resolve; the system host name when no local name is set.
  static func localHostName() -> String {
    guard let name = SCDynamicStoreCopyLocalHostName(nil) as String? else {
      return ProcessInfo.processInfo.hostName
    }
    return "\(name).local"
  }

  /// The menu opened: refresh health and redraw.
  func menuOpened() {
    controller.menuOpened()
    revision += 1
  }
}

/// What the menu's page items do on the real host; Quit is the kit's `MenuActions.quit`.
@MainActor
enum PageActions {
  /// Open the live page inside Monitor's native Dock window (no Safari).
  static func openPage(_ url: URL) {
    LivePageWindowController.shared.show(url: url)
  }

  /// Put `address` on the pasteboard, for typing into a tablet.
  static func copyAddress(_ address: String) {
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(address, forType: .string)
  }
}

/// System Settings and Finder actions invoked from Monitor's live SwiftUI views.
@MainActor
enum SystemActions {
  /// System Settings deep link for macOS Full Disk Access.
  static let fullDiskAccessSettingsURLString =
    "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
  /// System Settings deep link for macOS Automation permissions.
  static let automationSettingsURLString =
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"

  /// Open System Settings directly to the Full Disk Access pane.
  static func openFullDiskAccessSettings() {
    guard let url = URL(string: fullDiskAccessSettingsURLString) else { return }
    NSWorkspace.shared.open(url)
  }

  /// Open System Settings directly to the Automation pane.
  static func openAutomationSettings() {
    guard let url = URL(string: automationSettingsURLString) else { return }
    NSWorkspace.shared.open(url)
  }

  /// Reveal and select `url` in a Finder window.
  static func revealInFinder(_ url: URL) {
    NSWorkspace.shared.activateFileViewerSelecting([url])
  }
}
