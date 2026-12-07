// Renders the menu-bar label to pixels, so the drawing itself is under test: the size tests in
// GlyphSmokeTests pass whatever `drawSlot` does, because an `NSImage` drawing handler runs only
// when the image is drawn.
import AppKit
import Testing

@testable import MonitorCore
@testable import MonitorLive

/// The opacity below which a pixel counts as blank.
private let inkFloor: CGFloat = 0.05
/// How far either side of the slot's middle a centered mark's ink must reach, in points.
private let middleBand: CGFloat = 3

/// The label for `content` in `state`, drawn into a bitmap of its own size at `scale` pixels
/// per point, one by default.
@MainActor
private func render(
  _ content: LyricContent, _ state: BarPlayState = .playing, attention: Bool = false,
  scale: CGFloat = 1
) -> NSBitmapImageRep {
  let image = Glyph.labeled(
    playing: true, line: BarLine(state: state, content: content), attention: attention)
  let width = Int((image.size.width * scale).rounded(.up))
  let height = Int((image.size.height * scale).rounded(.up))
  guard
    let rep = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: width, pixelsHigh: height, bitsPerSample: 8,
      samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
      bytesPerRow: 0, bitsPerPixel: 0)
  else { fatalError("a bitmap of the label's size") }
  NSGraphicsContext.saveGraphicsState()
  NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
  image.draw(in: NSRect(x: 0, y: 0, width: width, height: height))
  NSGraphicsContext.restoreGraphicsState()
  return rep
}

/// The slot's left edge in the label: after the app's glyph and the gap.
@MainActor
private func slotStart() -> CGFloat {
  Glyph.template(playing: true).size.width + Glyph.lineGap
}

/// The strongest opacity in the columns `start..<end` of `rep`.
private func peakInk(_ rep: NSBitmapImageRep, from start: CGFloat, until end: CGFloat) -> CGFloat {
  var peak: CGFloat = 0
  for column in max(0, Int(start))..<min(rep.pixelsWide, Int(end)) {
    for row in 0..<rep.pixelsHigh {
      peak = max(peak, rep.colorAt(x: column, y: row)?.alphaComponent ?? 0)
    }
  }
  return peak
}

/// Every line and mark, playing or paused, with or without the attention dot, puts ink in the
/// slot: the drawing runs and draws something.
@MainActor
@Test(arguments: [
  LyricContent.line("an invented line"), .mark(.start), .mark(.gap), .mark(.end),
])
func everyContentDrawsInkInTheSlot(content: LyricContent) {
  for state in [BarPlayState.playing, .paused] {
    for attention in [false, true] {
      let rep = render(content, state, attention: attention)
      #expect(peakInk(rep, from: slotStart(), until: CGFloat(rep.pixelsWide)) > inkFloor)
    }
  }
}

/// A mark sits centered in the slot, so its ink crosses the slot's middle; a short line
/// starts at the left and leaves the middle blank.
@MainActor
@Test func aMarkIsCenteredAndAShortLineIsNot() {
  let middle = slotStart() + Glyph.lineMaxWidth / 2
  for mark in [LyricMark.start, .gap, .end] {
    let rep = render(.mark(mark))
    #expect(peakInk(rep, from: middle - middleBand, until: middle + middleBand) > inkFloor)
  }
  let short = render(.line("so"))
  #expect(peakInk(short, from: middle - middleBand, until: middle + middleBand) <= inkFloor)
}

/// The opacity at which a pixel counts as inked, for telling bars from the gap between them.
private let barInk: CGFloat = 0.5

/// How many pixels per point the barline test renders at, so a one-point bar spans whole
/// pixels wherever it lands.
private let fineScale: CGFloat = 4

/// The runs of inked columns along the slot's middle row of `rep`, as widths, left to right.
private func inkRuns(_ rep: NSBitmapImageRep, from start: CGFloat) -> [Int] {
  let row = rep.pixelsHigh / 2
  var runs: [Int] = []
  var current = 0
  for column in Int(start)..<rep.pixelsWide {
    if (rep.colorAt(x: column, y: row)?.alphaComponent ?? 0) >= barInk {
      current += 1
    } else if current > 0 {
      runs.append(current)
      current = 0
    }
  }
  return current > 0 ? runs + [current] : runs
}

/// The end mark draws as a final barline: across its middle, two inked runs with a blank gap
/// between, the thin bar first and the thick one wider, never one solid square.
@MainActor
@Test func theEndMarkDrawsAThinBarThenAThickBar() {
  let runs = inkRuns(render(.mark(.end), scale: fineScale), from: slotStart() * fineScale)
  #expect(runs.count == 2)
  if runs.count == 2 { #expect(runs[0] < runs[1]) }
}

/// The first and last rows of `rep` holding a pixel inked at `barInk` or more, in the
/// columns from `start` on, top first; nil when none does.
func inkedRows(_ rep: NSBitmapImageRep, from start: CGFloat = 0) -> ClosedRange<Int>? {
  var rows: [Int] = []
  for row in 0..<rep.pixelsHigh {
    let columns = max(0, Int(start))..<rep.pixelsWide
    if columns.contains(where: { (rep.colorAt(x: $0, y: row)?.alphaComponent ?? 0) >= barInk }) {
      rows.append(row)
    }
  }
  guard let first = rows.first, let last = rows.last else { return nil }
  return first...last
}

/// Whether two inked spans start and end within one pixel of each other.
func spansAgree(_ one: ClosedRange<Int>?, _ other: ClosedRange<Int>?) -> Bool {
  guard let one, let other else { return false }
  return abs(one.lowerBound - other.lowerBound) <= 1 && abs(one.upperBound - other.upperBound) <= 1
}

/// The barline stands as tall as the notes' ink, not their symbol's padded frame: drawn by the
/// same path at the same size, its top and bottom rows match the gap's notes' within a pixel.
@MainActor
@Test func theBarlineMatchesTheNotesInk() {
  let notes = inkedRows(render(.mark(.gap), scale: fineScale), from: slotStart() * fineScale)
  let barline = inkedRows(render(.mark(.end), scale: fineScale), from: slotStart() * fineScale)
  #expect(
    spansAgree(notes, barline),
    "notes \(String(describing: notes)), barline \(String(describing: barline))")
}

/// Paused, the pause symbol leads the slot; playing, nothing does, so a centered
/// mark leaves the slot's first em blank.
@MainActor
@Test func onlyPausedLeadsTheSlotWithASymbol() {
  // A symbol is about as wide as the line font is tall, so its first em holds it.
  let lead = Glyph.lineFont.pointSize
  let paused = render(.mark(.end), .paused)
  #expect(peakInk(paused, from: slotStart(), until: slotStart() + lead) > inkFloor)
  let playing = render(.mark(.end), .playing)
  #expect(peakInk(playing, from: slotStart(), until: slotStart() + lead) <= inkFloor)
}

/// Paused, the whole slot dims, symbols and words alike: its strongest ink is about half the
/// playing slot's.
@MainActor
@Test func pausedDimsTheWholeSlot() {
  let end = CGFloat(render(.line("an invented line")).pixelsWide)
  let playing = peakInk(render(.line("an invented line")), from: slotStart(), until: end)
  let paused = peakInk(render(.line("an invented line"), .paused), from: slotStart(), until: end)
  #expect(abs(paused - playing * Glyph.dimmedAlpha) < 0.1)
}
