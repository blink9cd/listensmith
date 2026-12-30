import Foundation

/// Output emitted by a single `Engine` snapshot or timer step.
public struct EngineOutput: Equatable, Sendable {
  /// Finished or flushed podcast listening segments to enqueue as `single` listens.
  public let closedPlays: [ClosedPlay]
  /// Optional live `playing_now` update to publish to `relay` (live Mac plays only).
  public let nowPlaying: NowPlayingEvent?
  /// `true` when `Engine.watermark` was created or updated and should be persisted after queueing.
  public let watermarkChanged: Bool

  public init(
    closedPlays: [ClosedPlay] = [],
    nowPlaying: NowPlayingEvent? = nil,
    watermarkChanged: Bool = false
  ) {
    self.closedPlays = closedPlays
    self.nowPlaying = nowPlaying
    self.watermarkChanged = watermarkChanged
  }
}

/// Active live Mac playback session tracked in memory between database flushes.
public struct ActiveSession: Equatable, Sendable {
  public let episodeUUID: String
  public var episode: EpisodeRow
  public let playId: String
  public let piece: Int
  public let startedAtUnix: Double
  public var heardMs: Int
  public var lastPlayheadSeconds: Double
  public var lastTickAt: Date
  public var pausedNotified: Bool
}

/// Mutable accumulator passed through per-episode transitions in a single snapshot pass.
struct SnapshotStep {
  var state: WatermarkState
  let widgetInfo: WidgetNowPlayingInfo?
  var closedPlays: [ClosedPlay] = []
  var latestNowPlaying: NowPlayingEvent?
}

/// Pure, deterministic state machine diffing Apple Podcasts `MTLibrary.sqlite` snapshots.
///
/// Implements first-run baseline (zero emissions), live Mac ticks with seek filtering
/// (`0 < delta <= elapsed * 4.5 + 5.0`), 15s `playing_now` pause timeout, 30-minute long-pause
/// split (ruling A5), return-to-start split (ruling A4), episode switch split, `playCount`
/// completion, and synced iPhone/iPad catch-up jumps (`isLive = false`, no `playing_now`).
public struct Engine: Sendable {
  /// Maximum wall-clock age (seconds) for an update to qualify as a live Mac tick.
  public static let liveRecencySeconds: TimeInterval = 15.0
  /// Idle timeout (seconds) before emitting a single `playing_now` `"paused"` event.
  public static let pauseTimeoutSeconds: TimeInterval = 15.0
  /// Long pause threshold (seconds, ruling A5) before flushing a piece and advancing `nextPiece`.
  public static let longPauseSeconds: TimeInterval = 1_800.0
  /// Minimum listening duration (milliseconds) required to emit a `single` listen.
  public static let minHeardMs = 2_000
  /// Maximum playhead (seconds) treated as return-to-start (ruling A4).
  public static let returnToStartThresholdSeconds = 3.0
  /// Maximum playback speed multiplier tolerated by the seek filter.
  public static let maxSpeedMultiplier = 4.5
  /// Extra slack (seconds) added to the seek filter threshold.
  public static let seekSlackSeconds = 5.0
  /// Minimum initial live poll window (seconds) so Apple Podcasts' ~10s flush cadence is accepted.
  public static let minInitialLiveWindowSeconds = 10.0
  /// Maximum piece number allowed by the contract (`1...999`).
  public static let maxPiece = 999
  /// Clock skew slack (seconds) when checking whether widget pause data is newer than the last tick.
  public static let widgetFreshnessSlackSeconds: TimeInterval = 1.0
  /// Clock/flush skew slack (seconds) when checking widget pause freshness on an idle live start.
  public static let idleWidgetFreshnessSlackSeconds: TimeInterval = 5.0
  /// Maximum backward offset (seconds) allowed when adopting widget playhead position on pause.
  public static let widgetPositionBackwardToleranceSeconds: Double = 5.0
  /// Maximum forward offset (seconds) allowed when adopting widget playhead position on pause.
  public static let widgetPositionForwardToleranceSeconds: Double = 20.0

  /// Persisted watermark state; `nil` until the first snapshot establishes a baseline.
  public internal(set) var watermark: WatermarkState?
  /// Currently active live Mac playback session, if any.
  public internal(set) var activeSession: ActiveSession?

  var lastPollAt: Date?
  let playIdGenerator: @Sendable () -> String

  public init(
    watermark: WatermarkState? = nil,
    playIdGenerator: @escaping @Sendable () -> String = { UUID().uuidString.lowercased() }
  ) {
    self.watermark = watermark
    self.playIdGenerator = playIdGenerator
  }

  /// `true` once a baseline watermark has been loaded or captured.
  public var hasBaseline: Bool {
    watermark != nil
  }

  /// Processes a fresh snapshot of played/in-progress rows from `MTLibrary.sqlite`.
  public mutating func processSnapshot(
    _ episodes: [EpisodeRow],
    at now: Date,
    widgetInfo: WidgetNowPlayingInfo? = nil
  ) -> EngineOutput {
    guard let existingState = watermark else {
      captureBaseline(episodes, at: now)
      return EngineOutput(closedPlays: [], nowPlaying: nil, watermarkChanged: true)
    }

    let changed = findChangedEpisodes(episodes, against: existingState)
    var step = SnapshotStep(state: existingState, widgetInfo: widgetInfo)
    for (row, old) in changed {
      handleChangedEpisode(row: row, old: old, now: now, step: &step)
    }

    watermark = step.state
    lastPollAt = now

    let timerOut = checkTimers(at: now)
    step.closedPlays.append(contentsOf: timerOut.closedPlays)
    let nowPlaying = step.latestNowPlaying ?? timerOut.nowPlaying
    return EngineOutput(
      closedPlays: step.closedPlays,
      nowPlaying: nowPlaying,
      watermarkChanged: !changed.isEmpty || timerOut.watermarkChanged
    )
  }

  /// Evaluates 15s pause and 30-minute long-pause timers when no database changes occurred.
  public mutating func checkTimers(at now: Date) -> EngineOutput {
    guard var session = activeSession else {
      return EngineOutput()
    }
    let idle = now.timeIntervalSince(session.lastTickAt)

    if idle >= Self.longPauseSeconds {
      return flushLongPause(session: session)
    }

    if idle >= Self.pauseTimeoutSeconds && !session.pausedNotified {
      session.pausedNotified = true
      activeSession = session
      let pausedEvent = NowPlayingEvent(
        episode: session.episode,
        playId: session.playId,
        state: .paused,
        positionSeconds: session.lastPlayheadSeconds,
        measuredAt: now.timeIntervalSince1970
      )
      return EngineOutput(closedPlays: [], nowPlaying: pausedEvent, watermarkChanged: false)
    }

    return EngineOutput()
  }

  /// Applies a widget now-playing snapshot to emit a near-instant `playing_now` `"paused"` event
  /// before the 15s idle timer elapses.
  public mutating func applyWidgetNowPlaying(
    _ info: WidgetNowPlayingInfo,
    at now: Date
  ) -> EngineOutput {
    guard var session = activeSession,
      !session.pausedNotified,
      !info.isPlaying
    else {
      return EngineOutput()
    }

    guard widgetMatchesEpisode(info, row: session.episode) else {
      return EngineOutput()
    }

    let minUpdatedAt = session.lastTickAt.timeIntervalSince1970 - Self.widgetFreshnessSlackSeconds
    guard info.updatedAtUnix >= minUpdatedAt else {
      return EngineOutput()
    }

    let pausePosition: Double
    if let widgetPos = info.positionSeconds,
      widgetPos >= session.lastPlayheadSeconds - Self.widgetPositionBackwardToleranceSeconds,
      widgetPos <= session.lastPlayheadSeconds + Self.widgetPositionForwardToleranceSeconds
    {
      pausePosition = widgetPos
    } else {
      pausePosition = session.lastPlayheadSeconds
    }

    session.pausedNotified = true
    session.lastPlayheadSeconds = pausePosition
    activeSession = session

    let pausedEvent = NowPlayingEvent(
      episode: session.episode,
      playId: session.playId,
      state: .paused,
      positionSeconds: pausePosition,
      measuredAt: min(info.updatedAtUnix, now.timeIntervalSince1970)
    )
    return EngineOutput(closedPlays: [], nowPlaying: pausedEvent, watermarkChanged: false)
  }

  private mutating func captureBaseline(_ episodes: [EpisodeRow], at now: Date) {
    var baseline: [String: EpisodeWatermark] = [:]
    for row in episodes {
      baseline[row.uuid] = EpisodeWatermark(
        playCount: row.playCount,
        playheadSeconds: row.playheadSeconds,
        lastDatePlayedUnix: row.lastDatePlayedUnix,
        playId: nil,
        nextPiece: 1
      )
    }
    watermark = WatermarkState(episodes: baseline)
    lastPollAt = now
  }

  private mutating func flushLongPause(session: ActiveSession) -> EngineOutput {
    var closedPlays: [ClosedPlay] = []
    var nextPlayId = session.playId
    var nextPiece = session.piece
    if session.heardMs > Self.minHeardMs {
      closedPlays.append(makeLiveClosedPlay(from: session))
      (nextPlayId, nextPiece) = nextPlayPiece(after: session.playId, piece: session.piece)
    }
    if var state = watermark, var entry = state.episodes[session.episodeUUID] {
      entry.playId = nextPlayId
      entry.nextPiece = nextPiece
      state.episodes[session.episodeUUID] = entry
      watermark = state
    }
    activeSession = nil
    return EngineOutput(closedPlays: closedPlays, nowPlaying: nil, watermarkChanged: true)
  }

  /// Advances `(playId, piece)` after emitting a piece, rolling over to a fresh `playId` at
  /// piece `1` once `maxPiece` (999) has been emitted.
  func nextPlayPiece(after playId: String, piece: Int) -> (playId: String, nextPiece: Int) {
    if piece >= Self.maxPiece {
      return (playIdGenerator(), 1)
    }
    return (playId, piece + 1)
  }

  private func findChangedEpisodes(
    _ episodes: [EpisodeRow],
    against state: WatermarkState
  ) -> [(EpisodeRow, EpisodeWatermark)] {
    var result: [(EpisodeRow, EpisodeWatermark)] = []
    for row in episodes {
      if let old = state.episodes[row.uuid] {
        if row.playCount > old.playCount
          || row.lastDatePlayedUnix > old.lastDatePlayedUnix
          || row.playheadSeconds != old.playheadSeconds
        {
          result.append((row, old))
        }
      } else {
        let syntheticOld = EpisodeWatermark(
          playCount: 0,
          playheadSeconds: 0.0,
          lastDatePlayedUnix: 0.0,
          playId: nil,
          nextPiece: 1
        )
        result.append((row, syntheticOld))
      }
    }
    result.sort { lhs, rhs in
      if lhs.0.lastDatePlayedUnix != rhs.0.lastDatePlayedUnix {
        return lhs.0.lastDatePlayedUnix < rhs.0.lastDatePlayedUnix
      }
      return lhs.0.uuid < rhs.0.uuid
    }
    return result
  }

  func widgetMatchesEpisode(_ info: WidgetNowPlayingInfo, row: EpisodeRow) -> Bool {
    guard let adamId = info.adamId, let storeTrackId = row.storeTrackId else {
      return false
    }
    return adamId == String(storeTrackId)
  }

  func makeLiveClosedPlay(from session: ActiveSession) -> ClosedPlay {
    ClosedPlay(
      episode: session.episode,
      playId: session.playId,
      piece: session.piece,
      listenedAt: Int(session.startedAtUnix.rounded(.down)),
      durationPlayedMs: session.heardMs,
      isLive: true
    )
  }
}
