import AppKit
import Testing

@testable import MonitorCore
@testable import MonitorLive

/// The bare playing glyph, as `Glyph.image(for:)` draws it with no line.
@MainActor
private func bareGlyph() -> NSImage {
  Glyph.template(Glyph.playingSymbol)
}

/// The full slot: the glyph, the gap, and the line's fixed width.
@MainActor
private func slotWidth() -> CGFloat {
  bareGlyph().size.width + Glyph.lineGap + Glyph.lineMaxWidth
}

/// A playing bar line saying `text`.
private func playing(_ text: String) -> BarLine {
  BarLine(state: .playing, content: .line(text))
}

/// The long line every size is measured against.
private let longLine = playing(String(repeating: "an invented lyric line ", count: 40))

@MainActor
@Test func aShortLineStillTakesTheWholeSlot() {
  let image = Glyph.labeled(Glyph.playingSymbol, line: playing("a short line"), attention: false)
  #expect(image.size.width == slotWidth())
  #expect(image.size.height >= bareGlyph().size.height)
}

/// Regression: the label resized with every line, so the menu bar jumped. A short line, a
/// middling one, and every mark, playing or paused, give the
/// size of a long line.
@MainActor
@Test(arguments: [
  LyricContent.line("so"), .line("an invented line of middling length"), .mark(.start),
  .mark(.gap), .mark(.end),
])
func everyLineGivesTheSameLabelSize(content: LyricContent) {
  let reference = Glyph.labeled(Glyph.playingSymbol, line: longLine, attention: false).size
  for state in [BarPlayState.playing, .paused] {
    let line = BarLine(state: state, content: content)
    #expect(Glyph.labeled(Glyph.playingSymbol, line: line, attention: false).size == reference)
  }
}

@MainActor
@Test func aMarkTakesTheWholeSlot() {
  let line = BarLine(state: .playing, content: .mark(.gap))
  let image = Glyph.labeled(Glyph.playingSymbol, line: line, attention: false)
  #expect(image.size.width == slotWidth())
}

@MainActor
@Test func thePausedSymbolKeepsTheSlot() {
  let line = BarLine(state: .paused, content: .line("an invented line"))
  let image = Glyph.labeled(Glyph.quietSymbol, line: line, attention: true)
  #expect(image.size.width == slotWidth())
}

/// Every symbol the bar and the box draw exists on this system, so none silently draws as
/// nothing.
@MainActor
@Test(arguments: [
  LyricMark.start.symbolName, LyricMark.gap.symbolName, LyricMark.end.symbolName,
  "pause.fill",
])
func everyMarkSymbolExists(name: String) {
  let image = Glyph.mark(name, description: "an invented description")
  #expect(image.size.width > 0)
  #expect(image.accessibilityDescription == "an invented description")
}

/// The marks draw small and light, at the bar font's own size.
@MainActor
@Test func theMarksAreSmallAndLightAtTheLineFontsSize() {
  let expected = NSImage.SymbolConfiguration(
    pointSize: Glyph.lineFont.pointSize, weight: .light, scale: .small)
  #expect(Glyph.markConfiguration == expected)
}

@MainActor
@Test func aLongLineIsCutAtTheCap() {
  let image = Glyph.labeled(Glyph.playingSymbol, line: longLine, attention: false)
  #expect(image.size.width == slotWidth())
}

@MainActor
@Test func theLabelIsATemplateWithoutTheDotAndNotWithIt() {
  let line = BarLine(state: .paused, content: .line("an invented line"))
  #expect(Glyph.labeled(Glyph.quietSymbol, line: line, attention: false).isTemplate)
  #expect(!Glyph.labeled(Glyph.quietSymbol, line: line, attention: true).isTemplate)
}

@MainActor
@Test func theLabelDescribesItsStateAndLine() {
  let image = Glyph.labeled(
    Glyph.playingSymbol, line: playing("an invented line"), attention: true)
  #expect(image.accessibilityDescription?.contains("playing, an invented line") == true)
}

@MainActor
@Test func theCapAndTheDimmingReadAsDecided() {
  #expect(Glyph.lineMaxWidth == 240)
  #expect(Glyph.dimmedAlpha == 0.5)
}

@MainActor
@Test func theLyricsBoxIsFourRowsTall() {
  #expect(LyricsBox.visibleRows == 4)
  #expect(LyricsBox.height(lineHeight: 10, spacing: 2) == 46)
}

@MainActor
@Test func theCurrentLineWrapsToTwoRowsAndTheOthersToOne() {
  #expect(LyricsBox.currentLineLimit == 2)
  #expect(LyricsBox.otherLineLimit == 1)
  // A capped current line and its two neighbors fill the box with whole rows.
  #expect(LyricsBox.currentLineLimit + 2 * LyricsBox.otherLineLimit == LyricsBox.visibleRows)
}

@MainActor
@Test func theRowBeforeTheCurrentOneSitsAtTheTop() {
  #expect(LyricsBox.topRow(current: 5) == 4)
  #expect(LyricsBox.topRow(current: 1) == 0)
  #expect(LyricsBox.topRow(current: 0) == 0)
  #expect(LyricsBox.topRow(current: nil) == 0)
}
