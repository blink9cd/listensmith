import Foundation

/// Coordinates Apple Podcasts `MTLibrary.sqlite` polling, Full Disk Access state transitions,
/// the playback `Engine`, atomic `watermark.json` persistence, durable queue delivery, live
/// `playing_now` updates, and atomic `status.json`.
///
/// Key invariants:
/// - Writes `watermark.json` atomically strictly AFTER all resulting `single` listens are queued.
/// - Skips opening SQLite when `(size, mtime)` of the database and `-wal` are unchanged.
/// - Transitions `access_state` between `"denied"`, `"missing"`, and `"ok"` automatically.
@MainActor
public final class PodcastsCoordinator {
  /// Normal poll interval (seconds) when database access is healthy.
  public static let pollInterval: TimeInterval = 2.0
  /// Backoff poll interval (seconds) while Full Disk Access is denied.
  public static let deniedPollInterval: TimeInterval = 15.0
  /// Interval between periodic queue drain attempts (seconds).
  public static let drainInterval: TimeInterval = 60.0

  /// Minimum playhead jump (seconds) that triggers transcript re-alignment on the same play.
  public static let realignSeekThresholdSeconds: Double = 30.0

  private static let deniedMessage = "Podcasts Full Disk Access is denied"
  private static let missingMessage = "Podcasts database not found"
  private static let unreadableMessage = "Podcasts database unreadable"

  private var engine: Engine
  private let reader: any PodcastsDatabaseReading
  private let watermarkStore: WatermarkStore
  private let queueStore: QueueStore
  private let queueDrainer: QueueDrainer
  private let nowPlayingSink: NetworkNowPlayingSink
  internal let supplementSink: NetworkSupplementSink?
  internal let transcriptContainerURL: URL?
  internal let transcriptAligner: (any TranscriptAligning)?
  internal let transcriptModeProvider: @Sendable () -> TranscriptMode
  private let widgetReader: (any WidgetNowPlayingReading)?
  private let statusStore: StatusStore
  private let version: String
  private let deviceIdentity: @Sendable () -> DeviceIdentity
  let onLog: (@Sendable (String) -> Void)?

  private var lastSignature: FileSignature?
  internal var lastSupplementPlayId: String?
  internal var sentTranscriptForPlayId = false
  internal var alignmentTask: Task<Void, Never>?
  internal var alignmentGeneration: UInt64 = 0
  internal var lastAlignedPlayheadSeconds: Double?
  internal var cachedTranscript: TimedTranscript?
  internal var lastSupplementEvent: NowPlayingEvent?
  internal var lastAppliedTranscriptMode: TranscriptMode?
  internal var lastAlignmentResult: TranscriptAlignmentResult?
  private var databaseError: String?
  private var persistenceError: String?
  private var watermarkCorrupt = false

  /// Whether the coordinator is running.
  public private(set) var running = false
  /// Current database access state (`"ok"`, `"denied"`, or `"missing"`).
  public private(set) var accessState: AccessState = .missing
  /// Whether `MTLibrary.sqlite` was found and accessible on the latest probe.
  public private(set) var dbFound = false
  /// Count of malformed/incomplete rows skipped during the latest SQLite read.
  public private(set) var skippedRows = 0
  /// Most recent operational error surfaced in `status.json`.
  public var lastError: String? {
    databaseError ?? persistenceError ?? queueDrainer.lastError ?? nowPlayingSink.lastError
      ?? supplementSink?.lastError
  }

  public init(
    reader: any PodcastsDatabaseReading,
    watermarkStore: WatermarkStore,
    queueStore: QueueStore,
    queueDrainer: QueueDrainer,
    nowPlayingSink: NetworkNowPlayingSink,
    statusStore: StatusStore,
    supplementSink: NetworkSupplementSink? = nil,
    transcriptContainerURL: URL? = nil,
    transcriptAligner: (any TranscriptAligning)? = nil,
    transcriptModeProvider: @escaping @Sendable () -> TranscriptMode = { .lines },
    widgetReader: (any WidgetNowPlayingReading)? = nil,
    engine: Engine? = nil,
    version: String = AdapterConfig.adapterVersion,
    deviceIdentity: @escaping @Sendable () -> DeviceIdentity = { DeviceIdentity() },
    onLog: (@Sendable (String) -> Void)? = nil
  ) {
    self.reader = reader
    self.watermarkStore = watermarkStore
    self.queueStore = queueStore
    self.queueDrainer = queueDrainer
    self.nowPlayingSink = nowPlayingSink
    self.supplementSink = supplementSink
    self.transcriptContainerURL = transcriptContainerURL
    self.transcriptAligner = transcriptAligner
    self.transcriptModeProvider = transcriptModeProvider
    self.widgetReader = widgetReader
    self.statusStore = statusStore
    self.version = version
    self.deviceIdentity = deviceIdentity
    self.onLog = onLog

    if let engine {
      self.engine = engine
    } else {
      do {
        let loaded = try watermarkStore.load()
        self.engine = Engine(watermark: loaded)
      } catch {
        self.engine = Engine(watermark: nil)
        self.watermarkCorrupt = true
        self.persistenceError = "watermark corrupt or unreadable"
        onLog?("failed to load watermark.json; refusing to overwrite: \(error)")
      }
    }
  }

  /// Recommended interval until the next `tick(now:)` call based on current `accessState`.
  public var recommendedPollInterval: TimeInterval {
    accessState == .denied ? Self.deniedPollInterval : Self.pollInterval
  }

  /// Runs one poll tick: probes `statSignature()`, reads SQLite only when changed (or on first
  /// run), enqueues listens before saving `watermark.json`, publishes `playing_now`, and writes
  /// `status.json`.
  ///
  /// - Returns: `true` if one or more closed listens were enqueued during this tick.
  @discardableResult
  public func tick(now: Date = Date()) -> Bool {
    running = true

    if watermarkCorrupt {
      persistStatus(at: now)
      return false
    }

    let signature: FileSignature
    do {
      signature = try reader.statSignature()
    } catch {
      handleDatabaseError(error, at: now)
      return false
    }

    accessState = .accessible
    dbFound = true
    databaseError = nil

    if let previous = lastSignature, previous == signature, engine.hasBaseline {
      return tickUnchangedSignature(at: now)
    }

    let readResult: EpisodeReadResult
    do {
      readResult = try reader.readPlayedEpisodesWithDiagnostics()
    } catch {
      handleDatabaseError(error, at: now)
      return false
    }

    skippedRows = readResult.skippedRows
    let priorEngine = engine
    let widgetInfo = engine.hasBaseline ? widgetReader?.readNowPlaying() : nil
    let output = engine.processSnapshot(readResult.episodes, at: now, widgetInfo: widgetInfo)

    let applied = apply(output)
    if applied {
      lastSignature = signature
      if engine.activeSession != nil {
        applyTranscriptModeChangeIfNeeded()
      }
    } else {
      // Restore full engine state (watermark, activeSession, lastPollAt) so next tick retries.
      engine = priorEngine
    }
    persistStatus(at: now)
    return applied && !output.closedPlays.isEmpty
  }

  private func tickUnchangedSignature(at now: Date) -> Bool {
    let priorEngine = engine
    let output = engine.checkTimers(at: now)
    let applied = apply(output)
    if applied {
      pollWidgetPauseIfNeeded(at: now)
      if engine.activeSession != nil {
        applyTranscriptModeChangeIfNeeded()
      }
    } else {
      engine = priorEngine
    }
    persistStatus(at: now)
    return applied && !output.closedPlays.isEmpty
  }

  /// Drains pending `single` listens to the local `store` and updates `status.json`.
  @discardableResult
  public func drainQueue(now: Date = Date()) async -> DrainOutcome {
    let outcome = await queueDrainer.drain()
    persistStatus(at: now)
    return outcome
  }

  /// Builds a snapshot of the current adapter health status.
  public func currentStatus(now: Date = Date()) -> AdapterStatus {
    let queueDepth = (try? queueStore.queueDepth()) ?? 0
    let refusedCount = (try? queueStore.refusedCount()) ?? 0
    return AdapterStatus(
      running: running,
      accessState: accessState,
      dbFound: dbFound,
      queueDepth: queueDepth,
      refusedCount: refusedCount,
      skippedRows: skippedRows,
      lastStoreOkAt: queueDrainer.lastSentAt?.timeIntervalSince1970,
      lastRelayOkAt: nowPlayingSink.lastOkAt?.timeIntervalSince1970,
      lastError: lastError,
      updatedAt: now.timeIntervalSince1970
    )
  }

  private func apply(_ output: EngineOutput) -> Bool {
    let identity = deviceIdentity()
    for play in output.closedPlays {
      do {
        _ = try queueStore.enqueue(
          play,
          version: version,
          device: identity.device,
          deviceType: identity.deviceType
        )
      } catch {
        persistenceError = "queue write failed"
        onLog?("failed to enqueue podcast listen: \(error)")
        return false
      }
    }

    if output.watermarkChanged, let watermark = engine.watermark {
      do {
        try watermarkStore.save(watermark)
      } catch {
        persistenceError = "watermark write failed"
        onLog?("failed to save watermark.json: \(error)")
        return false
      }
    }

    persistenceError = nil
    if let event = output.nowPlaying {
      nowPlayingSink.publish(event)
      publishSupplementIfNeeded(for: event)
    }
    return true
  }

  private func pollWidgetPauseIfNeeded(at now: Date) {
    guard let widgetReader,
      let session = engine.activeSession,
      !session.pausedNotified,
      let info = widgetReader.readNowPlaying()
    else {
      return
    }
    let output = engine.applyWidgetNowPlaying(info, at: now)
    if let event = output.nowPlaying {
      nowPlayingSink.publish(event)
      publishSupplementIfNeeded(for: event)
    }
  }

  private func handleDatabaseError(_ error: any Error, at now: Date) {
    if let accessError = error as? DatabaseAccessError {
      switch accessError {
      case .permissionDenied:
        accessState = .denied
        dbFound = false
        databaseError = Self.deniedMessage
      case .notFound:
        accessState = .missing
        dbFound = false
        databaseError = Self.missingMessage
      case .sqliteError(_, let message):
        databaseError = "\(Self.unreadableMessage): \(message)"
      }
    } else {
      databaseError = Self.unreadableMessage
    }
    onLog?("database probe/read failed: \(error)")
    persistStatus(at: now)
  }

  private func persistStatus(at now: Date) {
    let status = currentStatus(now: now)
    do {
      try statusStore.write(status)
    } catch {
      onLog?("failed to write status.json: \(error)")
    }
  }
}
