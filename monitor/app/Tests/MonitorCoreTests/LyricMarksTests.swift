import CoreGraphics
import Foundation
import Testing

@testable import MonitorCore

// MARK: the symbols

/// The marks' drawings, matching the live page's: one
/// note to start, three notes a space apart for a gap, a drawn final barline to end.
@Test func theMarksDrawingsMatchTheLivePage() {
  #expect(LyricMark.start.drawing == .symbol("music.note"))
  #expect(LyricMark.gap.drawing == .symbol("music.note"))
  #expect(LyricMark.end.drawing == .finalBarline)
  #expect(LyricMark.gapNotes == 3)
}

// MARK: the final barline

/// A thin bar, a gap, then a thick bar, each the mark's full height, left to right.
@Test func theFinalBarlineIsAThinBarAGapAndAThickBar() {
  let bars = FinalBarline.bars(height: 20)
  #expect(bars.thin == CGRect(x: 0, y: 0, width: 2, height: 20))
  #expect(bars.thick == CGRect(x: 6, y: 0, width: 6, height: 20))
  #expect(bars.size == CGSize(width: 12, height: 20))
  #expect(FinalBarline.width(height: 20) == 12)
}

/// At a small height every part keeps its floor, so the thin bar and the gap stay visible and
/// the thick bar stays the wider.
@Test func aSmallFinalBarlineKeepsItsFloors() {
  let bars = FinalBarline.bars(height: 4)
  #expect(bars.thin.width == FinalBarline.thinFloor)
  #expect(bars.thick.minX - bars.thin.maxX == FinalBarline.gapFloor)
  #expect(bars.thick.width == FinalBarline.thickFloor)
  #expect(bars.thick.width > bars.thin.width)
}

/// The final barline's parts at any height: a gap between the bars, the thick one wider.
@Test func theFinalBarlinesPartsHoldAtEveryHeight() {
  for height in stride(from: CGFloat(1), through: 40, by: 0.5) {
    let bars = FinalBarline.bars(height: height)
    #expect(bars.thick.minX > bars.thin.maxX)
    #expect(bars.thick.width > bars.thin.width)
    #expect(bars.thin.height == height && bars.thick.height == height)
  }
}

/// Playing shows no state symbol (a play symbol was tried and dropped); paused leads with
/// the pause symbol.
@Test func onlyThePausedStateHasASymbol() {
  #expect(BarPlayState.playing.symbolName == nil)
  #expect(BarPlayState.paused.symbolName == "pause.fill")
}

// MARK: the spoken words

@Test func theMarksHaveSpokenNames() {
  #expect(LyricMark.start.spokenName == "intro")
  #expect(LyricMark.gap.spokenName == "instrumental")
  #expect(LyricMark.end.spokenName == "end")
}

@Test func theStatesHaveSpokenNames() {
  #expect(BarPlayState.playing.spokenName == "playing")
  #expect(BarPlayState.paused.spokenName == "paused")
}

@Test func contentSpeaksItsWordsOrItsMark() {
  #expect(LyricContent.line("salt on the window").spokenText == "salt on the window")
  #expect(LyricContent.mark(.gap).spokenText == "instrumental")
}

@Test func aBarLineSpeaksItsStateThenItsContent() {
  #expect(
    BarLine(state: .playing, content: .line("lanterns low")).spokenText
      == "playing, lanterns low")
  #expect(BarLine(state: .paused, content: .mark(.end)).spokenText == "paused, end")
}
