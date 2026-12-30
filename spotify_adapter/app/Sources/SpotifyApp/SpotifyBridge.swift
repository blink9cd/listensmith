#if os(macOS)
  import AppKit
  import ApplicationServices
  import Foundation
  import SpotifyCore
  import os

  /// macOS `AutomationGate` backed by `AEDeterminePermissionToAutomateTarget` for Spotify.
  ///
  /// Checks `NSRunningApplication` first so permission probing never launches Spotify, and
  /// dispatches the blocking TCC call onto a dedicated serial queue off `@MainActor`.
  public final class SpotifyAutomationGate: AutomationGate, Sendable {
    private let queue = DispatchQueue(label: "\(AdapterConfig.bundleIdentifier).automation")

    public init() {}

    public func checkPermission(askUserIfNeeded: Bool) async -> AutomationState {
      await withCheckedContinuation { continuation in
        queue.async {
          let state = Self.checkPermissionSync(askUserIfNeeded: askUserIfNeeded)
          continuation.resume(returning: state)
        }
      }
    }

    private static func checkPermissionSync(askUserIfNeeded: Bool) -> AutomationState {
      guard SpotifyWorkspaceObserver.isSpotifyRunning() else {
        return .unknown
      }

      var target = AEAddressDesc()
      let bundleID = Array(SpotifyAppleScript.spotifyBundleIdentifier.utf8)
      let created = bundleID.withUnsafeBytes { bytes in
        AECreateDesc(
          DescType(typeApplicationBundleID),
          bytes.baseAddress,
          bytes.count,
          &target
        )
      }
      guard created == OSErr(noErr) else {
        return .denied
      }
      defer { AEDisposeDesc(&target) }

      let status = AEDeterminePermissionToAutomateTarget(
        &target,
        AEEventClass(typeWildCard),
        AEEventID(typeWildCard),
        askUserIfNeeded
      )
      if status == OSStatus(noErr) {
        return .granted
      }
      if status == OSStatus(procNotFound) {
        return .unknown
      }
      return .denied
    }
  }

  /// macOS `AppleScriptReader` backed by `NSAppleScript` against Spotify desktop.
  ///
  /// Always checks `NSRunningApplication` before executing so AppleScript can never launch
  /// Spotify while it is closed, and runs all `NSAppleScript` work on a dedicated serial queue
  /// off `@MainActor`.
  public final class SpotifyAppleScriptReader: AppleScriptReader, @unchecked Sendable {
    private let log = Logger(subsystem: AdapterConfig.bundleIdentifier, category: "applescript")
    private let queue = DispatchQueue(label: "\(AdapterConfig.bundleIdentifier).applescript")
    private var compiledScript: NSAppleScript?

    public init() {}

    public func readCurrentTrack() async -> Result<String, Error> {
      await withCheckedContinuation { continuation in
        queue.async {
          let outcome = self.readCurrentTrackSync()
          continuation.resume(returning: outcome)
        }
      }
    }

    private func readCurrentTrackSync() -> Result<String, Error> {
      guard SpotifyWorkspaceObserver.isSpotifyRunning() else {
        return .failure(AppleScriptReadError.spotifyNotRunning)
      }

      let script = loadCompiledScript()
      var errorDict: NSDictionary?
      let result = script.executeAndReturnError(&errorDict)
      if let errorDict {
        let code = errorDict[NSAppleScript.errorNumber] as? Int
        log.error("Spotify AppleScript read failed (code: \(code ?? 0, privacy: .public))")
        return .failure(AppleScriptReadError.scriptFailed(code: code))
      }
      guard let text = result.stringValue, !text.isEmpty else {
        return .failure(AppleScriptReadError.emptyResult)
      }
      return .success(text)
    }

    private func loadCompiledScript() -> NSAppleScript {
      if let existing = compiledScript {
        return existing
      }
      let script = NSAppleScript(source: SpotifyAppleScript.currentTrackSource)!
      var errorDict: NSDictionary?
      if !script.compileAndReturnError(&errorDict) {
        let code = errorDict?[NSAppleScript.errorNumber] as? Int
        log.error("Spotify AppleScript compile failed (code: \(code ?? 0, privacy: .public))")
      }
      compiledScript = script
      return script
    }
  }

  /// Observes Spotify launch/termination via `NSWorkspace` and playback changes via
  /// `DistributedNotificationCenter`, delivering callbacks on the main actor.
  @MainActor
  public final class SpotifyWorkspaceObserver {
    private var observers: [(center: NotificationCenter, token: any NSObjectProtocol)] = []

    public init() {}

    /// Returns `true` if `com.spotify.client` is currently running without launching it.
    public nonisolated static func isSpotifyRunning() -> Bool {
      !NSRunningApplication.runningApplications(
        withBundleIdentifier: SpotifyAppleScript.spotifyBundleIdentifier
      ).isEmpty
    }

    /// Starts observing Spotify launch, termination, and `PlaybackStateChanged` notices.
    public func start(
      onLaunch: @escaping @MainActor () -> Void,
      onTerminate: @escaping @MainActor () -> Void,
      onNotice: @escaping @MainActor (Result<TrackSnapshot, DroppedNoticeReason>) -> Void
    ) {
      stop()

      let workspace = NSWorkspace.shared.notificationCenter
      let distributed = DistributedNotificationCenter.default()

      let launchToken = workspace.addObserver(
        forName: NSWorkspace.didLaunchApplicationNotification,
        object: nil,
        queue: .main
      ) { note in
        let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
        guard app?.bundleIdentifier == SpotifyAppleScript.spotifyBundleIdentifier else { return }
        MainActor.assumeIsolated { onLaunch() }
      }

      let terminateToken = workspace.addObserver(
        forName: NSWorkspace.didTerminateApplicationNotification,
        object: nil,
        queue: .main
      ) { note in
        let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
        guard app?.bundleIdentifier == SpotifyAppleScript.spotifyBundleIdentifier else { return }
        MainActor.assumeIsolated { onTerminate() }
      }

      let noticeToken = distributed.addObserver(
        forName: Notification.Name(SpotifyAppleScript.playbackNoticeName),
        object: SpotifyAppleScript.spotifyBundleIdentifier,
        queue: .main
      ) { note in
        let parsed = NoticeParser.parse(note.userInfo ?? [:])
        MainActor.assumeIsolated { onNotice(parsed) }
      }

      observers = [
        (workspace, launchToken),
        (workspace, terminateToken),
        (distributed, noticeToken),
      ]
    }

    /// Unregisters all workspace and distributed notification observers.
    public func stop() {
      for entry in observers {
        entry.center.removeObserver(entry.token)
      }
      observers.removeAll()
    }
  }
#endif
