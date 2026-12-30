import Foundation

/// Coordinates Spotify desktop observation, Automation permission fallback, the playback
/// `Engine`, durable queue delivery, live `playing_now` updates, and atomic `status.json`.
///
/// Key invariants:
/// - Never invokes `appleScriptReader` when `spotifyRunning == false` or
///   `automationState != .granted`.
/// - Requests Automation permission (`askUserIfNeeded: true`) at most once, on first detection
///   of a running Spotify instance.
/// - When Automation is `.denied`, degrades cleanly to notice-only mode and silently re-checks
///   (`askUserIfNeeded: false`) on each `60s` drain tick and on Spotify relaunch.
@MainActor
public final class Coordinator {
  /// Interval between AppleScript poll ticks while Spotify is running and granted.
  public static let pollInterval: TimeInterval = 2.0
  /// Interval between queue drain and silent permission re-check ticks.
  public static let drainInterval: TimeInterval = 60.0

  private static let automationDeniedErrorCodes: Set<Int> = [-1743, -1744]
  private static let queueWriteFailedMessage = "queue write failed"

  private var engine: Engine
  private let queueStore: QueueStore
  private let queueDrainer: QueueDrainer
  private let nowPlayingSink: NetworkNowPlayingSink
  private let statusStore: StatusStore
  private let automationGate: any AutomationGate
  private let appleScriptReader: any AppleScriptReader
  private let version: String
  private let deviceIdentity: @Sendable () -> DeviceIdentity
  private let onLog: (@Sendable (String) -> Void)?

  private var hasPromptedAutomation = false
  private var lastHeartbeatAt: Date?

  /// Whether `start` has been called.
  public private(set) var running = false
  /// Whether Spotify desktop is currently running.
  public private(set) var spotifyRunning = false
  /// Current macOS Automation permission state for Spotify desktop.
  public private(set) var automationState: AutomationState = .unknown
  /// Total number of malformed or unrecognized `PlaybackStateChanged` notices dropped.
  public private(set) var droppedNotices = 0
  /// Most recent operational error surfaced in `status.json`.
  public private(set) var lastError: String?

  public init(
    engine: Engine = Engine(),
    queueStore: QueueStore,
    queueDrainer: QueueDrainer,
    nowPlayingSink: NetworkNowPlayingSink,
    statusStore: StatusStore,
    automationGate: any AutomationGate,
    appleScriptReader: any AppleScriptReader,
    version: String = AdapterConfig.adapterVersion,
    deviceIdentity: @escaping @Sendable () -> DeviceIdentity = { DeviceIdentity() },
    onLog: (@Sendable (String) -> Void)? = nil
  ) {
    self.engine = engine
    self.queueStore = queueStore
    self.queueDrainer = queueDrainer
    self.nowPlayingSink = nowPlayingSink
    self.statusStore = statusStore
    self.automationGate = automationGate
    self.appleScriptReader = appleScriptReader
    self.version = version
    self.deviceIdentity = deviceIdentity
    self.onLog = onLog
  }

  /// Initializes lifecycle state on adapter startup and writes the initial `status.json`.
  public func start(spotifyInitiallyRunning: Bool, at now: Date) async {
    running = true
    spotifyRunning = spotifyInitiallyRunning
    if spotifyInitiallyRunning {
      await checkAutomationOnRunningSpotify()
    }
    persistStatus(at: now)
  }

  /// Marks the adapter stopped and writes `running = false` to `status.json`.
  public func stop(at now: Date) {
    running = false
    persistStatus(at: now)
  }

  /// Handles `NSWorkspace.didLaunchApplicationNotification` for Spotify desktop.
  public func handleSpotifyLaunched(at now: Date) async {
    spotifyRunning = true
    await checkAutomationOnRunningSpotify()
    persistStatus(at: now)
  }

  /// Handles `NSWorkspace.didTerminateApplicationNotification` for Spotify desktop.
  ///
  /// Closes any open play (`> 2.0s` enqueued), flushes `"stopped"` to `relay`, stops polling,
  /// and writes `status.json`.
  public func handleSpotifyTerminated(at now: Date) {
    spotifyRunning = false
    lastHeartbeatAt = nil
    let output = engine.spotifyQuit(at: now)
    apply(output, at: now)
    persistStatus(at: now)
  }

  /// Handles a `com.spotify.client.PlaybackStateChanged` notification payload.
  ///
  /// Invalid notices increment `droppedNotices` in `status.json` and log a concise diagnostic.
  /// Valid notices trigger an immediate AppleScript read when `.granted` (falling back to the
  /// notice snapshot if the read fails), or run directly in notice-only mode when `.denied`.
  public func handlePlaybackNotice(_ userInfo: [AnyHashable: Any], at now: Date) async {
    await handleParsedNotice(NoticeParser.parse(userInfo), at: now)
  }

  /// Handles a pre-parsed `PlaybackStateChanged` result (`Sendable`), allowing macOS
  /// notification observers to parse `Notification.userInfo` before hopping to `@MainActor`.
  public func handleParsedNotice(
    _ result: Result<TrackSnapshot, DroppedNoticeReason>,
    at now: Date
  ) async {
    switch result {
    case .failure(let reason):
      droppedNotices += 1
      onLog?("dropped Spotify notice: \(reason.rawValue)")
      persistStatus(at: now)
    case .success(let noticeSnapshot):
      if !spotifyRunning && noticeSnapshot.state != .stopped {
        spotifyRunning = true
        await checkAutomationOnRunningSpotify()
      }
      let snapshotToIngest = await resolveNoticeSnapshot(noticeSnapshot)
      let output = engine.ingest(snapshotToIngest, at: now)
      apply(output, at: now)
      persistStatus(at: now)
    }
  }

  /// Handles the `2.0s` poll timer tick.
  ///
  /// Never calls AppleScript when Spotify is not running or Automation is not `.granted`.
  /// Emits `30s` `playing_now` heartbeats while playing in both AppleScript and notice-only modes.
  public func handlePollTick(at now: Date) async {
    guard spotifyRunning else { return }

    if automationState == .granted {
      var shouldWriteStatus = false
      switch await appleScriptReader.readCurrentTrack() {
      case .success(let raw):
        switch AppleScriptParser.parse(raw) {
        case .success(let snapshot):
          let output = engine.ingest(snapshot, at: now)
          apply(output, at: now)
          if !output.closedPlays.isEmpty {
            shouldWriteStatus = true
          }
        case .failure(let reason):
          onLog?("dropped AppleScript reply: \(reason.rawValue)")
        }
      case .failure(let error):
        if Self.isAutomationDeniedError(error) {
          automationState = .denied
          shouldWriteStatus = true
        }
        onLog?("AppleScript read failed: \(error)")
      }
      emitHeartbeatIfDue(at: now)
      if shouldWriteStatus {
        persistStatus(at: now)
      }
      return
    }

    if automationState == .denied {
      emitHeartbeatIfDue(at: now)
    }
  }

  /// Handles the `60.0s` drain timer tick.
  ///
  /// Silently re-checks Automation permission (`askUserIfNeeded: false`) while Spotify is
  /// running in `.denied` mode, drains the durable listen queue, and updates `status.json`.
  public func handleDrainTick(at now: Date) async {
    if spotifyRunning && automationState == .denied {
      let updated = await automationGate.checkPermission(askUserIfNeeded: false)
      if updated == .granted {
        automationState = .granted
      }
    }

    let outcome = await queueDrainer.drain()
    switch outcome {
    case .drained:
      lastError = nil
    case .stopped(let error):
      lastError = error
    case .idle:
      break
    }
    persistStatus(at: now)
  }

  /// Prompts Automation permission once on first running Spotify detection; on subsequent
  /// launches while not `.granted`, silently re-checks (`askUserIfNeeded: false`).
  private func checkAutomationOnRunningSpotify() async {
    if !hasPromptedAutomation {
      hasPromptedAutomation = true
      automationState = await automationGate.checkPermission(askUserIfNeeded: true)
    } else if automationState != .granted {
      let updated = await automationGate.checkPermission(askUserIfNeeded: false)
      if updated == .granted {
        automationState = .granted
      }
    }
  }

  /// When Automation is `.granted`, prefers a live AppleScript read (which includes
  /// `artworkUrl` and exact `player position`) and falls back to `noticeSnapshot` on error.
  private func resolveNoticeSnapshot(_ noticeSnapshot: TrackSnapshot) async -> TrackSnapshot {
    guard automationState == .granted, spotifyRunning else {
      return noticeSnapshot
    }
    switch await appleScriptReader.readCurrentTrack() {
    case .success(let raw):
      if case .success(let scriptSnapshot) = AppleScriptParser.parse(raw) {
        return scriptSnapshot
      }
      return noticeSnapshot
    case .failure(let error):
      if Self.isAutomationDeniedError(error) {
        automationState = .denied
      }
      return noticeSnapshot
    }
  }

  private static func isAutomationDeniedError(_ error: Error) -> Bool {
    if case AppleScriptReadError.scriptFailed(let code) = error,
      let code,
      automationDeniedErrorCodes.contains(code)
    {
      return true
    }
    return false
  }

  private func apply(_ output: EngineOutput, at now: Date) {
    let identity = deviceIdentity()
    if !output.closedPlays.isEmpty {
      var writeFailed = false
      for play in output.closedPlays {
        do {
          _ = try queueStore.enqueue(
            play,
            version: version,
            device: identity.device,
            deviceType: identity.deviceType
          )
        } catch {
          writeFailed = true
          lastError = Self.queueWriteFailedMessage
          onLog?("failed to enqueue closed play: \(error)")
        }
      }
      if !writeFailed && lastError == Self.queueWriteFailedMessage {
        lastError = nil
      }
    }
    if let event = output.nowPlaying {
      nowPlayingSink.publish(event)
      lastHeartbeatAt = now
    }
  }

  private func emitHeartbeatIfDue(at now: Date) {
    guard let play = engine.openPlay, play.pausedAt == nil else { return }
    if let last = lastHeartbeatAt, now.timeIntervalSince(last) < Engine.heartbeatInterval {
      return
    }
    if let event = engine.heartbeat(at: now) {
      nowPlayingSink.publish(event)
      lastHeartbeatAt = now
    }
  }

  private func persistStatus(at now: Date) {
    let queueDepth = (try? queueStore.queueDepth()) ?? 0
    let refusedCount = (try? queueStore.refusedCount()) ?? 0
    let effectiveError = lastError ?? queueDrainer.lastError ?? nowPlayingSink.lastError
    let status = AdapterStatus(
      running: running,
      automationState: automationState,
      spotifyRunning: spotifyRunning,
      queueDepth: queueDepth,
      refusedCount: refusedCount,
      droppedNotices: droppedNotices,
      lastStoreOkAt: queueDrainer.lastSentAt?.timeIntervalSince1970,
      lastRelayOkAt: nowPlayingSink.lastOkAt?.timeIntervalSince1970,
      lastError: effectiveError,
      updatedAt: now.timeIntervalSince1970
    )
    do {
      try statusStore.write(status)
    } catch {
      onLog?("failed to write status.json: \(error)")
    }
  }
}
