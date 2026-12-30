import Testing

@testable import PodcastsCore

@Test func liveShazamSliceFrameBoundsRejectsOutOfRangeAndShortSlices() {
  #expect(
    LiveShazamSliceMatcher.sliceFrameBounds(
      sampleRate: 44_100,
      fileLength: 44_100 * 10,
      startSeconds: 100.0,
      durationSeconds: 12.0
    ) == nil
  )
  #expect(
    LiveShazamSliceMatcher.sliceFrameBounds(
      sampleRate: 44_100,
      fileLength: 44_100 * 2,
      startSeconds: 0.0,
      durationSeconds: 12.0
    ) == nil
  )
}

@Test func timedTranscriptShiftedClampsNegativeOverflowToZero() {
  let negativeTranscript = TimedTranscript(
    lines: [TranscriptLine(ms: -1, end: -1, text: "Neg")],
    durationSeconds: 10.0
  )
  let underflowed = negativeTranscript.shifted(byOffsetMs: Int.min)
  #expect(underflowed.lines.first?.ms == 0)
}
