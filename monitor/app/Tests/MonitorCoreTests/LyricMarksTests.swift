import Testing

@testable import MonitorCore

// MARK: the symbols

/// The marks' SF Symbols, matching the live page's: one note to
/// start, three notes a space apart for a gap, a filled square to end.
@Test func theMarksSymbolsMatchTheLivePage() {
  #expect(LyricMark.start.symbolName == "music.note")
  #expect(LyricMark.gap.symbolName == "music.note")
  #expect(LyricMark.end.symbolName == "stop.fill")
  #expect(LyricMark.gapNotes == 3)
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
