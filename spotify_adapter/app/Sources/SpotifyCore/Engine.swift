import Foundation

/// Active play state tracked by `Engine` until it closes or splits on a long pause.
public struct OpenPlay: Codable, Equatable, Sendable {
  /// Most complete track snapshot observed for this play.
  public var snapshot: TrackSnapshot
  /// Lowercase UUID shared across pause-split pieces of the same play.
  public var playId: String
  /// Piece number within the play (`1...999`).
  public var piece: Int
  /// Unix timestamp (seconds) when this piece began.
  public var startedAt: Double
  /// Accumulated heard seconds for this piece.
  public var heardSeconds: Double
  /// Last observed playback position in seconds.
  public var lastPositionSeconds: Double
  /// Unix timestamp (seconds) when the play was paused (or interrupted by an ad); `nil` while playing.
  public var pausedAt: Double?
  /// `true` while a Spotify ad is temporarily pausing accumulation on this play.
  public var inAdBreak: Bool

  public init(
    snapshot: TrackSnapshot,
    playId: String,
    piece: Int = 1,
    startedAt: Double,
    heardSeconds: Double = 0.0,
    lastPositionSeconds: Double = 0.0,
    pausedAt: Double? = nil,
    inAdBreak: Bool = false
  ) {
    self.snapshot = snapshot
    self.playId = playId
    self.piece = piece
    self.startedAt = startedAt
    self.heardSeconds = heardSeconds
    self.lastPositionSeconds = lastPositionSeconds
    self.pausedAt = pausedAt
    self.inAdBreak = inAdBreak
  }
}

/// Outputs produced by a single `Engine` state transition.
public struct EngineOutput: Equatable, Sendable {
  /// Finished plays (or pause-split pieces) whose `heardSeconds > Engine.minimumHeard`.
  public var closedPlays: [ClosedPlay]
  /// Optional live `playing_now` update to forward to the relay.
  public var nowPlaying: NowPlayingEvent?

  public init(closedPlays: [ClosedPlay] = [], nowPlaying: NowPlayingEvent? = nil) {
    self.closedPlays = closedPlays
    self.nowPlaying = nowPlaying
  }
}

/// Pure Spotify playback state machine.
///
/// Tracks heard time across polls and notices without reading a wall clock or touching disk:
/// - Plays heard for `<= minimumHeard` seconds are dropped.
/// - Position intervals whose delta differs from wall elapsed time by more than `scrubTolerance`
///   are treated as scrubs (0s credited) and emit an updated `NowPlayingEvent`.
/// - Jumping back into `<= repeatWindow` from strictly past `repeatWindow` starts a new play.
/// - Pauses of `>= pauseSplit` seconds close the current piece and increment `ls_piece`,
///   rolling over to a new `ls_play_id` with `piece = 1` past `lastPiece`.
/// - Spotify ads (`.advertisement`) pause accumulation on any open play without emitting ad metadata or
///   closing the song prematurely.
public struct Engine: Sendable {
  /// Minimum heard seconds (exclusive) required to emit a `ClosedPlay`.
  public static let minimumHeard: Double = 2.0
  /// Expected polling interval while playing, in seconds.
  public static let pollInterval: Double = 2.0
  /// Maximum allowed drift between position delta and elapsed wall time, in seconds.
  public static let scrubTolerance: Double = 1.5
  /// Start-of-track window (seconds) that a jump back into counts as a repeat.
  public static let repeatWindow: Double = 3.0
  /// Pause duration (seconds) that splits a play into a new piece.
  public static let pauseSplit: Double = 1800.0
  /// Interval (seconds) between live `playing_now` heartbeats while playing.
  public static let heartbeatInterval: Double = 30.0
  /// Maximum `ls_piece` value before rolling over to a fresh `ls_play_id`.
  public static let lastPiece: Int = 999

  private let newPlayId: @Sendable () -> String
  /// Currently open play, if any.
  public private(set) var openPlay: OpenPlay?
  /// Timestamp of the last input processed by the engine.
  private var lastEventAt: Double?
  /// Timestamp when `openPlay.lastPositionSeconds` was last measured.
  private var lastReadAt: Double?

  public init(newPlayId: @escaping @Sendable () -> String = { UUID().uuidString.lowercased() }) {
    self.newPlayId = newPlayId
  }

  /// Processes a parsed `TrackSnapshot` observed at `now`.
  public mutating func ingest(_ snapshot: TrackSnapshot, at now: Date) -> EngineOutput {
    let time = now.timeIntervalSince1970
    observe(time)

    if snapshot.kind == .advertisement {
      return applyAd(at: time)
    }
    if snapshot.state == .stopped {
      return closeAll(at: time)
    }

    guard let current = openPlay,
      current.snapshot.trackId == snapshot.trackId,
      !isRepeat(snapshot, of: current)
    else {
      let closed = closeOpenPlay()
      let started = beginPlay(snapshot, at: time)
      return EngineOutput(closedPlays: closed, nowPlaying: started)
    }

    return applyOpenTrack(snapshot, current: current, at: time)
  }

  /// Emits a `playing_now` heartbeat at `now` only when a non-paused play is active.
  public func heartbeat(at now: Date) -> NowPlayingEvent? {
    let time = now.timeIntervalSince1970
    guard let play = openPlay, play.pausedAt == nil else { return nil }
    if let last = lastEventAt, time - last > Self.pauseSplit {
      return nil
    }
    return makeNowPlaying(play, state: .playing, at: time)
  }

  /// Handles Spotify quitting: emits `"stopped"` for any open play and closes it if `> 2.0s`.
  public mutating func spotifyQuit(at now: Date) -> EngineOutput {
    let time = now.timeIntervalSince1970
    observe(time)
    return closeAll(at: time)
  }

  /// Applies the sleep rule (a gap longer than `pauseSplit` while playing implies a pause
  /// starting at the previous event) and updates `lastEventAt`.
  private mutating func observe(_ time: Double) {
    if let last = lastEventAt,
      time - last > Self.pauseSplit,
      var play = openPlay,
      play.pausedAt == nil
    {
      play.pausedAt = last
      openPlay = play
    }
    lastEventAt = time
  }

  /// Pauses accumulation on any open play during an ad without emitting ad metadata.
  private mutating func applyAd(at time: Double) -> EngineOutput {
    guard var play = openPlay else { return EngineOutput() }
    if play.pausedAt == nil {
      play.pausedAt = time
    }
    play.inAdBreak = true
    openPlay = play
    lastReadAt = nil
    return EngineOutput()
  }

  /// Handles an update for the currently open track (pause, resume, steady poll, or scrub).
  private mutating func applyOpenTrack(
    _ snapshot: TrackSnapshot,
    current: OpenPlay,
    at time: Double
  ) -> EngineOutput {
    var play = current
    play.snapshot = mergedSnapshot(existing: current.snapshot, incoming: snapshot)

    if let pausedAt = play.pausedAt {
      return applyWhilePaused(snapshot, play: play, pausedAt: pausedAt, at: time)
    }

    if let position = snapshot.positionSeconds {
      let jumped = creditPosition(position, to: &play, at: time)
      if snapshot.state == .paused {
        play.pausedAt = time
        openPlay = play
        return EngineOutput(nowPlaying: makeNowPlaying(play, state: .paused, at: time))
      }
      openPlay = play
      let event = jumped ? makeNowPlaying(play, state: .playing, at: time) : nil
      return EngineOutput(nowPlaying: event)
    }

    // Notice without a position field.
    guard snapshot.state == .paused else {
      openPlay = play
      return EngineOutput()
    }
    if let readAt = lastReadAt {
      let carry = max(0.0, min(time - readAt, Self.pollInterval))
      play.heardSeconds += carry
      play.lastPositionSeconds = carriedPosition(of: play, at: time)
      lastReadAt = time
    }
    play.pausedAt = time
    openPlay = play
    return EngineOutput(nowPlaying: makeNowPlaying(play, state: .paused, at: time))
  }

  /// Handles an update while the open play is paused or in an ad break.
  private mutating func applyWhilePaused(
    _ snapshot: TrackSnapshot,
    play initial: OpenPlay,
    pausedAt: Double,
    at time: Double
  ) -> EngineOutput {
    var play = initial
    if let position = snapshot.positionSeconds {
      play.lastPositionSeconds = position
      lastReadAt = time
    } else {
      lastReadAt = nil
    }

    guard snapshot.state == .playing else {
      openPlay = play
      return EngineOutput()
    }

    var closed: [ClosedPlay] = []
    if time - pausedAt >= Self.pauseSplit {
      closed = closedPlayIfEligible(play)
      if !closed.isEmpty {
        play = splitPiece(play, at: time)
      } else {
        play.startedAt = time
        play.heardSeconds = 0.0
      }
    }
    play.pausedAt = nil
    play.inAdBreak = false
    openPlay = play
    return EngineOutput(
      closedPlays: closed,
      nowPlaying: makeNowPlaying(play, state: .playing, at: time)
    )
  }

  /// Credits heard time for a position read when within `scrubTolerance`, returning `true` on scrub.
  private mutating func creditPosition(
    _ position: Double,
    to play: inout OpenPlay,
    at time: Double
  ) -> Bool {
    var jumped = false
    if let readAt = lastReadAt {
      let elapsed = time - readAt
      let moved = position - play.lastPositionSeconds
      jumped = abs(moved - elapsed) > Self.scrubTolerance
      if !jumped {
        play.heardSeconds += max(0.0, min(moved, elapsed))
      }
    }
    play.lastPositionSeconds = position
    lastReadAt = time
    return jumped
  }

  /// Opens a new play for `snapshot` and returns its initial `NowPlayingEvent`.
  private mutating func beginPlay(_ snapshot: TrackSnapshot, at time: Double) -> NowPlayingEvent {
    let isPaused = snapshot.state == .paused
    let initialPosition = max(0.0, snapshot.positionSeconds ?? 0.0)
    let play = OpenPlay(
      snapshot: snapshot,
      playId: nextPlayId(),
      piece: 1,
      startedAt: time,
      heardSeconds: 0.0,
      lastPositionSeconds: initialPosition,
      pausedAt: isPaused ? time : nil,
      inAdBreak: false
    )
    openPlay = play
    lastReadAt = snapshot.positionSeconds != nil ? time : nil
    return makeNowPlaying(play, state: snapshot.state, at: time)
  }

  /// Emits `"stopped"` and closes any active play.
  private mutating func closeAll(at time: Double) -> EngineOutput {
    guard let play = openPlay else { return EngineOutput() }
    let stopped = makeNowPlaying(play, state: .stopped, at: time)
    let closed = closeOpenPlay()
    return EngineOutput(closedPlays: closed, nowPlaying: stopped)
  }

  /// Clears `openPlay` and returns a `ClosedPlay` if it cleared `minimumHeard`.
  private mutating func closeOpenPlay() -> [ClosedPlay] {
    guard let play = openPlay else { return [] }
    openPlay = nil
    lastReadAt = nil
    return closedPlayIfEligible(play)
  }

  private func closedPlayIfEligible(_ play: OpenPlay) -> [ClosedPlay] {
    guard play.heardSeconds > Self.minimumHeard else { return [] }
    let closed = ClosedPlay(
      snapshot: play.snapshot,
      playId: play.playId,
      piece: play.piece,
      startedAt: play.startedAt,
      heardSeconds: play.heardSeconds
    )
    return [closed]
  }

  /// Advances `piece` after a pause split, rolling over to a new `playId` past `lastPiece`.
  private func splitPiece(_ play: OpenPlay, at time: Double) -> OpenPlay {
    var next = play
    if play.piece >= Self.lastPiece {
      next.playId = nextPlayId()
      next.piece = 1
    } else {
      next.piece += 1
    }
    next.startedAt = time
    next.heardSeconds = 0.0
    return next
  }

  /// Returns `true` when `snapshot` jumped back into `repeatWindow` from strictly past it.
  private func isRepeat(_ snapshot: TrackSnapshot, of play: OpenPlay) -> Bool {
    guard let position = snapshot.positionSeconds else { return false }
    return play.lastPositionSeconds > Self.repeatWindow && position <= Self.repeatWindow
  }
}

extension Engine {
  /// Preserves richer metadata (such as AppleScript `artworkUrl`) when a sparser notice arrives.
  private func mergedSnapshot(
    existing: TrackSnapshot,
    incoming: TrackSnapshot
  ) -> TrackSnapshot {
    var merged = incoming
    merged.album = incoming.album ?? existing.album
    merged.albumArtist = incoming.albumArtist ?? existing.albumArtist
    merged.durationSeconds = incoming.durationSeconds ?? existing.durationSeconds
    merged.artworkUrl = incoming.artworkUrl ?? existing.artworkUrl
    merged.spotifyUrl = incoming.spotifyUrl ?? existing.spotifyUrl
    merged.trackNumber = incoming.trackNumber ?? existing.trackNumber
    merged.discNumber = incoming.discNumber ?? existing.discNumber
    return merged
  }

  private func makeNowPlaying(
    _ play: OpenPlay,
    state: PlayerState,
    at time: Double
  ) -> NowPlayingEvent {
    NowPlayingEvent(
      snapshot: play.snapshot,
      playId: play.playId,
      state: state,
      positionSeconds: carriedPosition(of: play, at: time),
      measuredAt: time
    )
  }

  /// Projects `lastPositionSeconds` forward while playing, clamped to `pauseSplit` and track duration.
  private func carriedPosition(of play: OpenPlay, at time: Double) -> Double {
    guard play.pausedAt == nil, let readAt = lastReadAt else {
      return max(0.0, play.lastPositionSeconds)
    }
    let elapsed = min(max(0.0, time - readAt), Self.pauseSplit)
    let carried = max(0.0, play.lastPositionSeconds + elapsed)
    if let duration = play.snapshot.durationSeconds, duration > 0 {
      return min(carried, duration)
    }
    return carried
  }

  private func nextPlayId() -> String {
    newPlayId().lowercased()
  }
}
