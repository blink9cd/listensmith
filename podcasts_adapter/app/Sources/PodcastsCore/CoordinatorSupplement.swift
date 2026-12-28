import Foundation

private struct SupplementNotes: Sendable {
  let episode: String?
  let show: String?
}

private struct AlignmentRequest: Sendable {
  let playId: String
  let generation: UInt64
  let transcript: TimedTranscript
  let notes: SupplementNotes
}

extension PodcastsCoordinator {
  /// Suspends until any in-flight transcript alignment task finishes.
  public func waitForAlignment() async {
    await alignmentTask?.value
  }

  internal func publishSupplementIfNeeded(for event: NowPlayingEvent) {
    if event.state == .stopped {
      resetSupplementState()
      return
    }
    guard let supplementSink else {
      return
    }
    let mode = transcriptModeProvider()
    let isNewPlay = lastSupplementPlayId != event.playId
    lastSupplementEvent = event

    if !isNewPlay && lastAppliedTranscriptMode != nil && mode != lastAppliedTranscriptMode {
      applyTranscriptMode(mode, for: event, sink: supplementSink)
      return
    }
    if isNewPlay {
      cachedTranscript = nil
      lastAlignmentResult = nil
      lastAppliedTranscriptMode = mode
      if mode == .off {
        let notes = cleanSupplementNotes(for: event.episode)
        let payload = SupplementPayload(
          playId: event.playId,
          episodeNotes: notes.episode,
          showNotes: notes.show
        )
        publishSynchronously(payload, isNewPlay: true, hasTranscript: false, sink: supplementSink)
        return
      }
    } else {
      if mode == .off {
        return
      }
      let didSeek = shouldRealignForSeek(isNewPlay: false, positionSeconds: event.positionSeconds)
      if sentTranscriptForPlayId && !didSeek {
        return
      }
    }

    publishTranscriptSupplement(
      for: event,
      isNewPlay: isNewPlay,
      mode: mode,
      sink: supplementSink
    )
  }

  internal func applyTranscriptModeChangeIfNeeded() {
    guard let supplementSink,
      let event = lastSupplementEvent
    else {
      return
    }
    let mode = transcriptModeProvider()
    guard mode != lastAppliedTranscriptMode else {
      return
    }
    applyTranscriptMode(mode, for: event, sink: supplementSink)
  }

  private func publishTranscriptSupplement(
    for event: NowPlayingEvent,
    isNewPlay: Bool,
    mode: TranscriptMode,
    sink: NetworkSupplementSink
  ) {
    let transcript: TimedTranscript?
    if !isNewPlay, let cachedTranscript {
      transcript = cachedTranscript
    } else {
      let loaded = loadTranscript(for: event.episode)
      cachedTranscript = loaded
      transcript = loaded
    }
    if !isNewPlay && transcript == nil {
      return
    }

    let notes = cleanSupplementNotes(for: event.episode)
    if let transcriptAligner, let transcript {
      startAlignment(
        for: event,
        transcript: transcript,
        notes: notes,
        aligner: transcriptAligner,
        sink: sink
      )
      return
    }

    let payload = SupplementPayload(
      playId: event.playId,
      episodeNotes: notes.episode,
      showNotes: notes.show,
      transcript: transcript,
      includeWords: mode == .words
    )
    publishSynchronously(
      payload,
      isNewPlay: isNewPlay,
      hasTranscript: transcript != nil,
      sink: sink
    )
  }

  private func applyTranscriptMode(
    _ mode: TranscriptMode,
    for event: NowPlayingEvent,
    sink: NetworkSupplementSink
  ) {
    lastAppliedTranscriptMode = mode
    let notes = cleanSupplementNotes(for: event.episode)
    if mode == .off {
      cancelAlignment()
      sentTranscriptForPlayId = false
      sink.publish(
        SupplementPayload(
          playId: event.playId,
          episodeNotes: notes.episode,
          showNotes: notes.show,
          clearLyrics: true
        )
      )
      return
    }

    let includeWords = mode == .words
    if let transcript = cachedTranscript, let result = lastAlignmentResult {
      let payload = buildAlignedPayload(
        result: result,
        playId: event.playId,
        notes: notes,
        transcript: transcript,
        includeWords: includeWords
      )
      sink.publish(payload)
      sentTranscriptForPlayId = true
      return
    }

    let transcript = cachedTranscript ?? loadTranscript(for: event.episode)
    cachedTranscript = transcript
    guard let transcript else { return }
    if let transcriptAligner {
      startAlignment(
        for: event,
        transcript: transcript,
        notes: notes,
        aligner: transcriptAligner,
        sink: sink
      )
      return
    }
    let payload = SupplementPayload(
      playId: event.playId,
      episodeNotes: notes.episode,
      showNotes: notes.show,
      transcript: transcript,
      includeWords: includeWords
    )
    publishSynchronously(payload, isNewPlay: false, hasTranscript: true, sink: sink)
  }

  private func cleanSupplementNotes(for episode: EpisodeRow) -> SupplementNotes {
    SupplementNotes(
      episode: TextCleaner.cleanNotes(
        plain: episode.episodeDescriptionPlain,
        html: episode.episodeDescriptionHTML,
        maxBytes: TextCleaner.maxEpisodeNotesBytes
      ),
      show: TextCleaner.cleanNotes(
        plain: nil,
        html: episode.showDescription,
        maxBytes: TextCleaner.maxShowNotesBytes
      )
    )
  }

  private func publishSynchronously(
    _ payload: SupplementPayload,
    isNewPlay: Bool,
    hasTranscript: Bool,
    sink: NetworkSupplementSink
  ) {
    if isNewPlay {
      cancelAlignment()
    }
    if !payload.isEmpty {
      sink.publish(payload)
      lastSupplementPlayId = payload.playId
      sentTranscriptForPlayId = hasTranscript
    } else {
      lastSupplementPlayId = payload.playId
      sentTranscriptForPlayId = false
    }
  }

  private func cancelAlignment() {
    alignmentGeneration &+= 1
    alignmentTask?.cancel()
    alignmentTask = nil
    lastAlignedPlayheadSeconds = nil
    lastAlignmentResult = nil
  }

  private func resetSupplementState() {
    cancelAlignment()
    lastSupplementPlayId = nil
    sentTranscriptForPlayId = false
    cachedTranscript = nil
    lastSupplementEvent = nil
    lastAppliedTranscriptMode = nil
  }

  private func shouldRealignForSeek(isNewPlay: Bool, positionSeconds: Double) -> Bool {
    guard transcriptAligner != nil,
      !isNewPlay,
      sentTranscriptForPlayId,
      let lastAlignedPlayheadSeconds
    else {
      return false
    }
    return abs(positionSeconds - lastAlignedPlayheadSeconds) >= Self.realignSeekThresholdSeconds
  }

  private func startAlignment(
    for event: NowPlayingEvent,
    transcript: TimedTranscript,
    notes: SupplementNotes,
    aligner: any TranscriptAligning,
    sink: NetworkSupplementSink
  ) {
    let isNewPlay = lastSupplementPlayId != event.playId
    alignmentGeneration &+= 1
    let generation = alignmentGeneration
    alignmentTask?.cancel()
    lastAlignmentResult = nil
    let episode = event.episode
    let playhead = event.positionSeconds
    lastSupplementPlayId = event.playId
    sentTranscriptForPlayId = true
    lastAlignedPlayheadSeconds = playhead

    if isNewPlay && (notes.episode != nil || notes.show != nil) {
      sink.publish(
        SupplementPayload(
          playId: event.playId,
          episodeNotes: notes.episode,
          showNotes: notes.show
        )
      )
    }

    let request = AlignmentRequest(
      playId: event.playId,
      generation: generation,
      transcript: transcript,
      notes: notes
    )
    alignmentTask = Task { [weak self] in
      let result = await aligner.align(
        episode: episode,
        transcript: transcript,
        playheadSeconds: playhead
      )
      self?.finishAlignment(result: result, request: request, sink: sink)
    }
  }

  private func finishAlignment(
    result: TranscriptAlignmentResult,
    request: AlignmentRequest,
    sink: NetworkSupplementSink
  ) {
    guard alignmentGeneration == request.generation else {
      return
    }
    lastAlignmentResult = result
    logAlignmentResult(result)
    let payload = buildAlignedPayload(
      result: result,
      playId: request.playId,
      notes: request.notes,
      transcript: request.transcript,
      includeWords: lastAppliedTranscriptMode == .words
    )
    sink.publish(payload)
  }

  private func logAlignmentResult(_ result: TranscriptAlignmentResult) {
    switch result {
    case .aligned(let offsetMs):
      onLog?("transcript alignment: aligned offsetMs=\(offsetMs)")
    case .unchanged:
      onLog?("transcript alignment: unchanged")
    case .driftedUnaligned:
      onLog?("transcript alignment: driftedUnaligned (untimed fallback)")
    }
  }

  private func buildAlignedPayload(
    result: TranscriptAlignmentResult,
    playId: String,
    notes: SupplementNotes,
    transcript: TimedTranscript,
    includeWords: Bool
  ) -> SupplementPayload {
    switch result {
    case .aligned(let offsetMs):
      return SupplementPayload(
        playId: playId,
        episodeNotes: notes.episode,
        showNotes: notes.show,
        transcript: transcript.shifted(byOffsetMs: offsetMs),
        includeWords: includeWords
      )
    case .unchanged:
      return SupplementPayload(
        playId: playId,
        episodeNotes: notes.episode,
        showNotes: notes.show,
        transcript: transcript,
        includeWords: includeWords
      )
    case .driftedUnaligned:
      return SupplementPayload(
        playId: playId,
        episodeNotes: notes.episode,
        showNotes: notes.show,
        untimedTranscript: transcript.plainText()
      )
    }
  }

  private func loadTranscript(for episode: EpisodeRow) -> TimedTranscript? {
    guard let containerURL = transcriptContainerURL,
      let transcriptIdentifier = episode.transcriptIdentifier,
      let storeTrackId = episode.storeTrackId,
      let url = TTMLParser.resolveTranscriptURL(
        containerURL: containerURL,
        transcriptIdentifier: transcriptIdentifier,
        storeTrackId: storeTrackId
      ),
      let data = BoundedFileReader.readData(at: url, maxBytes: TTMLParser.maxFileBytes)
    else {
      return nil
    }
    return TTMLParser.parse(data: data)
  }
}
