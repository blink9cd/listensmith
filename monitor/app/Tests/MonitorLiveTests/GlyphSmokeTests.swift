import AppKit
import Testing

@testable import MonitorCore
@testable import MonitorLive

/// The bare playing glyph, as `Glyph.image(for:)` draws it with no line.
@MainActor
private func bareGlyph() -> NSImage {
  Glyph.template(playing: true)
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
  let image = Glyph.labeled(playing: true, line: playing("a short line"), attention: false)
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
  let reference = Glyph.labeled(playing: true, line: longLine, attention: false).size
  for state in [BarPlayState.playing, .paused] {
    let line = BarLine(state: state, content: content)
    #expect(Glyph.labeled(playing: true, line: line, attention: false).size == reference)
  }
}

@MainActor
@Test func aMarkTakesTheWholeSlot() {
  let line = BarLine(state: .playing, content: .mark(.gap))
  let image = Glyph.labeled(playing: true, line: line, attention: false)
  #expect(image.size.width == slotWidth())
}

@MainActor
@Test func thePausedSymbolKeepsTheSlot() {
  let line = BarLine(state: .paused, content: .line("an invented line"))
  let image = Glyph.labeled(playing: false, line: line, attention: true)
  #expect(image.size.width == slotWidth())
}

/// Every symbol the bar and the box draw exists on this system, so none silently draws as
/// nothing.
@MainActor
@Test(arguments: ["music.note", "pause.fill"])
func everyMarkSymbolExists(name: String) {
  let image = Glyph.mark(name, description: "an invented description")
  #expect(image.size.width > 0)
  #expect(image.accessibilityDescription == "an invented description")
}

/// Every mark's image is a template read aloud as the mark's name, so none silently draws as
/// nothing or reads as a symbol's name.
@MainActor
@Test(arguments: [LyricMark.start, .gap, .end])
func everyMarkHasANamedTemplateImage(mark: LyricMark) {
  let image = Glyph.markImage(mark)
  #expect(image.size.width > 0)
  #expect(image.isTemplate)
  #expect(image.accessibilityDescription == mark.spokenName)
}

/// The end mark is a drawn final barline, never a font character or a square: in the note
/// marks' frame, and as wide as the parts of a barline as tall as the note's ink.
@MainActor
@Test func theEndMarkIsAFinalBarlineInTheNotesFrame() {
  let note = Glyph.markImage(.start)
  let ink = Glyph.inkSpan(of: note)
  let end = Glyph.markImage(.end).size
  #expect(end.height == note.size.height)
  #expect(end.width == FinalBarline.width(height: ink.upperBound - ink.lowerBound))
}

/// A symbol's ink sits inside its padded frame: strictly shorter than the frame, and within it.
@MainActor
@Test func theNotesInkIsInsideItsFrame() {
  let note = Glyph.markImage(.start)
  let ink = Glyph.inkSpan(of: note)
  #expect(ink.lowerBound > 0)
  #expect(ink.upperBound < note.size.height)
}

/// An image that draws nothing spans its whole frame, so a missing symbol keeps a barline.
@MainActor
@Test func aBlankImageSpansItsWholeFrame() {
  let blank = NSImage(size: NSSize(width: 4, height: 6), flipped: false) { _ in true }
  #expect(Glyph.inkSpan(of: blank) == 0...6)
  #expect(Glyph.inkSpan(of: NSImage()) == 0...0)
}

/// The box's barline matches the box's notes: the system font's size, small and light, the
/// note's frame for its frame and the note's ink for its bars.
@MainActor
@Test func theBoxBarlineTakesTheBoxNotesFrameAndInk() throws {
  let configuration = NSImage.SymbolConfiguration(
    pointSize: NSFont.systemFontSize, weight: .light, scale: .small)
  let note = try #require(
    NSImage(systemSymbolName: "music.note", accessibilityDescription: nil)?
      .withSymbolConfiguration(configuration))
  #expect(LyricsBox.markHeight == note.size.height)
  #expect(LyricsBox.markInk == Glyph.inkSpan(of: note))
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
  let image = Glyph.labeled(playing: true, line: longLine, attention: false)
  #expect(image.size.width == slotWidth())
}

@MainActor
@Test func theLabelIsATemplateWithoutTheDotAndNotWithIt() {
  let line = BarLine(state: .paused, content: .line("an invented line"))
  #expect(Glyph.labeled(playing: false, line: line, attention: false).isTemplate)
  #expect(!Glyph.labeled(playing: false, line: line, attention: true).isTemplate)
}

@MainActor
@Test func theLabelDescribesItsStateAndLine() {
  let image = Glyph.labeled(
    playing: true, line: playing("an invented line"), attention: true)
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
