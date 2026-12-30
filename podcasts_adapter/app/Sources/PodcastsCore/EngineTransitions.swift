import Foundation

extension Engine {
  mutating func handleChangedEpisode(
    row: EpisodeRow,
    old: EpisodeWatermark,
    now: Date,
    step: inout SnapshotStep
  ) {
    let nowUnix = now.timeIntervalSince1970
    let isRecent = abs(nowUnix - row.lastDatePlayedUnix) <= Self.liveRecencySeconds
    let lastDateAdvanced = row.lastDatePlayedUnix > old.lastDatePlayedUnix

    if row.playCount > old.playCount {
      handleCompletion(row: row, old: old, isRecent: isRecent, now: now, step: &step)
      return
    }

    if let session = activeSession, session.episodeUUID == row.uuid {
      handleActiveSessionTick(
        row: row,
        old: old,
        session: session,
        now: now,
        step: &step
      )
      return
    }

    let delta = row.playheadSeconds - old.playheadSeconds
    let pollElapsed = lastPollAt.map { max(now.timeIntervalSince($0), 2.0) } ?? 15.0
    let liveWindow = max(pollElapsed, Self.minInitialLiveWindowSeconds)
    let isPlausibleLiveDelta =
      delta <= 0 || delta <= liveWindow * Self.maxSpeedMultiplier + Self.seekSlackSeconds
    let isLiveStart =
      lastDateAdvanced
      && isRecent
      && (row.playState == 1 || row.playheadSeconds != old.playheadSeconds)
      && isPlausibleLiveDelta

    if isLiveStart {
      if activeSession == nil,
        let info = step.widgetInfo,
        !info.isPlaying,
        widgetMatchesEpisode(info, row: row),
        info.updatedAtUnix >= row.lastDatePlayedUnix - Self.idleWidgetFreshnessSlackSeconds
      {
        step.state.episodes[row.uuid] = EpisodeWatermark(
          playCount: old.playCount,
          playheadSeconds: row.playheadSeconds,
          lastDatePlayedUnix: row.lastDatePlayedUnix,
          playId: old.playId,
          nextPiece: old.nextPiece
        )
        return
      }
      startLiveSession(row: row, old: old, now: now, step: &step)
    } else {
      handleSyncedPartialJump(row: row, old: old, step: &step)
    }
  }

  private mutating func handleCompletion(
    row: EpisodeRow,
    old: EpisodeWatermark,
    isRecent: Bool,
    now: Date,
    step: inout SnapshotStep
  ) {
    if var session = activeSession, session.episodeUUID == row.uuid {
      if isRecent {
        addFinalCompletionDelta(row: row, session: &session, now: now)
        session.episode = row
        if session.heardMs > Self.minHeardMs {
          step.closedPlays.append(makeLiveClosedPlay(from: session))
        }
        activeSession = nil
      } else {
        let updatedOld = flushActiveSessionForSync(session: session, old: old, step: &step)
        appendSyncedCompletion(row: row, old: updatedOld, step: &step)
      }
    } else {
      appendSyncedCompletion(row: row, old: old, step: &step)
    }

    step.state.episodes[row.uuid] = EpisodeWatermark(
      playCount: row.playCount,
      playheadSeconds: row.playheadSeconds,
      lastDatePlayedUnix: row.lastDatePlayedUnix,
      playId: nil,
      nextPiece: 1
    )
  }

  private mutating func flushActiveSessionForSync(
    session: ActiveSession,
    old: EpisodeWatermark,
    step: inout SnapshotStep
  ) -> EpisodeWatermark {
    var updatedOld = old
    updatedOld.playheadSeconds = session.lastPlayheadSeconds
    if session.heardMs > Self.minHeardMs {
      step.closedPlays.append(makeLiveClosedPlay(from: session))
      let advanced = nextPlayPiece(after: session.playId, piece: session.piece)
      updatedOld.playId = advanced.playId
      updatedOld.nextPiece = advanced.nextPiece
    } else {
      updatedOld.playId = session.playId
      updatedOld.nextPiece = session.piece
    }
    activeSession = nil
    return updatedOld
  }

  private func addFinalCompletionDelta(
    row: EpisodeRow,
    session: inout ActiveSession,
    now: Date
  ) {
    let elapsed = max(now.timeIntervalSince(session.lastTickAt), 1.0)
    let maxAllowed = elapsed * Self.maxSpeedMultiplier + Self.seekSlackSeconds
    if row.playheadSeconds > session.lastPlayheadSeconds {
      let delta = row.playheadSeconds - session.lastPlayheadSeconds
      if delta > 0 && delta <= maxAllowed {
        session.heardMs += Int((delta * 1000.0).rounded())
      }
    } else if row.playheadSeconds == 0, let duration = row.durationSeconds, duration > 0 {
      let remaining = duration - session.lastPlayheadSeconds
      if remaining > 0 && remaining <= maxAllowed {
        session.heardMs += Int((remaining * 1000.0).rounded())
      }
    }
  }

  private func appendSyncedCompletion(
    row: EpisodeRow,
    old: EpisodeWatermark,
    step: inout SnapshotStep
  ) {
    let playedSeconds: Double
    if let duration = row.durationSeconds, duration.isFinite, duration > 0 {
      let remaining =
        old.playheadSeconds > 0 ? max(duration - old.playheadSeconds, 0) : duration
      playedSeconds = min(remaining, duration)
    } else {
      playedSeconds = max(old.playheadSeconds, 0)
    }
    let playedMs = Int((playedSeconds * 1000.0).rounded())
    guard playedMs > Self.minHeardMs else { return }

    let playId = old.playId ?? playIdGenerator()
    step.closedPlays.append(
      ClosedPlay(
        episode: row,
        playId: playId,
        piece: old.nextPiece,
        listenedAt: Int(row.lastDatePlayedUnix.rounded(.down)),
        durationPlayedMs: playedMs,
        isLive: false
      )
    )
  }

  private mutating func handleActiveSessionTick(
    row: EpisodeRow,
    old: EpisodeWatermark,
    session initialSession: ActiveSession,
    now: Date,
    step: inout SnapshotStep
  ) {
    var session = initialSession
    let nowUnix = now.timeIntervalSince1970
    let isLive =
      row.lastDatePlayedUnix > old.lastDatePlayedUnix
      && abs(nowUnix - row.lastDatePlayedUnix) <= Self.liveRecencySeconds

    guard isLive && (row.playState == 1 || row.playheadSeconds != old.playheadSeconds) else {
      let updatedOld = flushActiveSessionForSync(session: session, old: old, step: &step)
      handleSyncedPartialJump(row: row, old: updatedOld, step: &step)
      return
    }

    if let info = step.widgetInfo,
      !info.isPlaying,
      widgetMatchesEpisode(info, row: row),
      info.updatedAtUnix
        >= session.lastTickAt.timeIntervalSince1970 - Self.widgetFreshnessSlackSeconds
    {
      handlePausedActiveSessionTick(row: row, session: &session, now: now, step: &step)
      return
    }

    // Return within 3s of 0 after > 2s heard starts a fresh play_id.
    if row.playheadSeconds <= Self.returnToStartThresholdSeconds
      && session.heardMs > Self.minHeardMs
      && session.lastPlayheadSeconds > Self.returnToStartThresholdSeconds
    {
      restartActiveSession(row: row, session: session, now: now, step: &step)
      return
    }

    let elapsed = max(now.timeIntervalSince(session.lastTickAt), 1.0)
    let delta = row.playheadSeconds - session.lastPlayheadSeconds
    if delta > 0 && delta <= elapsed * Self.maxSpeedMultiplier + Self.seekSlackSeconds {
      session.heardMs += Int((delta * 1000.0).rounded())
    }
    session.episode = row
    session.lastPlayheadSeconds = row.playheadSeconds
    session.lastTickAt = now
    session.pausedNotified = false
    activeSession = session

    recordLiveWatermarkAndNowPlaying(row: row, session: session, nowUnix: nowUnix, step: &step)
  }

  private mutating func handlePausedActiveSessionTick(
    row: EpisodeRow,
    session: inout ActiveSession,
    now: Date,
    step: inout SnapshotStep
  ) {
    let nowUnix = now.timeIntervalSince1970
    session.episode = row
    session.lastPlayheadSeconds = row.playheadSeconds
    step.state.episodes[row.uuid] = EpisodeWatermark(
      playCount: row.playCount,
      playheadSeconds: row.playheadSeconds,
      lastDatePlayedUnix: row.lastDatePlayedUnix,
      playId: session.playId,
      nextPiece: session.piece
    )
    if !session.pausedNotified {
      session.pausedNotified = true
      step.latestNowPlaying = NowPlayingEvent(
        episode: row,
        playId: session.playId,
        state: .paused,
        positionSeconds: row.playheadSeconds,
        measuredAt: min(row.lastDatePlayedUnix, nowUnix)
      )
    }
    activeSession = session
  }

  private mutating func restartActiveSession(
    row: EpisodeRow,
    session: ActiveSession,
    now: Date,
    step: inout SnapshotStep
  ) {
    let nowUnix = now.timeIntervalSince1970
    step.closedPlays.append(makeLiveClosedPlay(from: session))
    let freshId = playIdGenerator()
    let restarted = ActiveSession(
      episodeUUID: row.uuid,
      episode: row,
      playId: freshId,
      piece: 1,
      startedAtUnix: nowUnix,
      heardMs: 0,
      lastPlayheadSeconds: row.playheadSeconds,
      lastTickAt: now,
      pausedNotified: false
    )
    activeSession = restarted
    recordLiveWatermarkAndNowPlaying(row: row, session: restarted, nowUnix: nowUnix, step: &step)
  }

  private mutating func startLiveSession(
    row: EpisodeRow,
    old: EpisodeWatermark,
    now: Date,
    step: inout SnapshotStep
  ) {
    // Episode switch: flush any existing active session, preserving its playId for resume.
    if let previous = activeSession {
      var nextPlayId = previous.playId
      var nextPiece = previous.piece
      if previous.heardMs > Self.minHeardMs {
        step.closedPlays.append(makeLiveClosedPlay(from: previous))
        (nextPlayId, nextPiece) = nextPlayPiece(after: previous.playId, piece: previous.piece)
      }
      if var prevEntry = step.state.episodes[previous.episodeUUID] {
        prevEntry.playId = nextPlayId
        prevEntry.nextPiece = nextPiece
        step.state.episodes[previous.episodeUUID] = prevEntry
      }
    }

    let delta = row.playheadSeconds - old.playheadSeconds
    let playId = old.playId ?? playIdGenerator()
    let initialHeardMs = delta > 0 ? Int((delta * 1000.0).rounded()) : 0
    let nowUnix = now.timeIntervalSince1970
    let session = ActiveSession(
      episodeUUID: row.uuid,
      episode: row,
      playId: playId,
      piece: old.nextPiece,
      startedAtUnix: nowUnix,
      heardMs: initialHeardMs,
      lastPlayheadSeconds: row.playheadSeconds,
      lastTickAt: now,
      pausedNotified: false
    )
    activeSession = session
    recordLiveWatermarkAndNowPlaying(row: row, session: session, nowUnix: nowUnix, step: &step)
  }

  private static let maxExtrapolationLagSeconds: Double = 5.0
  private static let maxPlaybackRate: Double = 16.0

  private func extrapolatedLivePosition(for row: EpisodeRow, at nowUnix: Double) -> Double {
    let lag = min(max(nowUnix - row.lastDatePlayedUnix, 0.0), Self.maxExtrapolationLagSeconds)
    let rate: Double
    if let configured = row.playbackRate, configured.isFinite, configured > 0,
      configured <= Self.maxPlaybackRate
    {
      rate = configured
    } else {
      rate = 1.0
    }
    let advanced = row.playheadSeconds + lag * rate
    if let duration = row.durationSeconds, duration.isFinite, duration > 0 {
      return min(advanced, duration)
    }
    return advanced
  }

  private func recordLiveWatermarkAndNowPlaying(
    row: EpisodeRow,
    session: ActiveSession,
    nowUnix: Double,
    step: inout SnapshotStep
  ) {
    step.latestNowPlaying = NowPlayingEvent(
      episode: row,
      playId: session.playId,
      state: .playing,
      positionSeconds: extrapolatedLivePosition(for: row, at: nowUnix),
      measuredAt: nowUnix
    )
    step.state.episodes[row.uuid] = EpisodeWatermark(
      playCount: row.playCount,
      playheadSeconds: row.playheadSeconds,
      lastDatePlayedUnix: row.lastDatePlayedUnix,
      playId: session.playId,
      nextPiece: session.piece
    )
  }

  private func handleSyncedPartialJump(
    row: EpisodeRow,
    old: EpisodeWatermark,
    step: inout SnapshotStep
  ) {
    let delta = row.playheadSeconds - old.playheadSeconds
    var updatedPlayId = old.playId
    var updatedNextPiece = old.nextPiece

    if delta > 2.0 {
      let clampedDelta: Double
      if let duration = row.durationSeconds, duration.isFinite, duration > 0 {
        clampedDelta = min(delta, duration)
      } else {
        clampedDelta = delta
      }
      let playedMs = Int((clampedDelta * 1000.0).rounded())
      if playedMs > Self.minHeardMs {
        let playId = old.playId ?? playIdGenerator()
        step.closedPlays.append(
          ClosedPlay(
            episode: row,
            playId: playId,
            piece: old.nextPiece,
            listenedAt: Int(row.lastDatePlayedUnix.rounded(.down)),
            durationPlayedMs: playedMs,
            isLive: false
          )
        )
        let advanced = nextPlayPiece(after: playId, piece: old.nextPiece)
        updatedPlayId = advanced.playId
        updatedNextPiece = advanced.nextPiece
      }
    }

    step.state.episodes[row.uuid] = EpisodeWatermark(
      playCount: row.playCount,
      playheadSeconds: row.playheadSeconds,
      lastDatePlayedUnix: row.lastDatePlayedUnix,
      playId: updatedPlayId,
      nextPiece: updatedNextPiece
    )
  }
}
