// The lyric line's slot beside the menu-bar glyph: the state symbol, then the line's words
// at the left or a mark centered in the slot.
//
// Excluded from coverage as a real-host seam: AppKit drawing only. Its sizes and its symbols
// are checked by MonitorLiveTests; how it looks is checked by eye.
import AppKit
import MonitorCore

extension Glyph {
  /// The space between the state symbol and the line's words, in points.
  static let stateGap: CGFloat = 4

  /// The lyric line's font, the menu bar's own.
  static var lineFont: NSFont { NSFont.menuBarFont(ofSize: 0) }

  /// Every mark's drawing: the line font's size, small and light, so a symbol sits
  /// with the words rather than over them.
  static var markConfiguration: NSImage.SymbolConfiguration {
    NSImage.SymbolConfiguration(pointSize: lineFont.pointSize, weight: .light, scale: .small)
  }

  /// The SF Symbol `name` in the marks' configuration, as a template described as
  /// `description`; an empty image if the system lacks the symbol.
  static func mark(_ name: String, description: String) -> NSImage {
    let image =
      NSImage(systemSymbolName: name, accessibilityDescription: description)?
      .withSymbolConfiguration(markConfiguration) ?? NSImage()
    image.isTemplate = true
    return image
  }

  /// The image `lyricMark` draws as in the bar, read aloud as its name: its SF Symbol, or the
  /// final barline in the note symbol's frame, spanning the note's ink, so it stands exactly
  /// as tall as the notes beside it at the bar's size.
  static func markImage(_ lyricMark: LyricMark) -> NSImage {
    switch lyricMark.drawing {
    case .symbol(let name):
      return mark(name, description: lyricMark.spokenName)
    case .finalBarline:
      let note = mark(noteSymbol, description: "")
      return finalBarline(
        frameHeight: note.size.height, ink: inkSpan(of: note), description: lyricMark.spokenName)
    }
  }

  /// How many pixels per point `inkSpan` measures at: a quarter point is finer than any
  /// screen draws the marks.
  static let inkScale: CGFloat = 4

  /// The opacity at which `inkSpan` counts a pixel as ink: half, the edge a reader sees.
  static let inkOpacity: CGFloat = 0.5

  /// The heights, in points from the bottom of `image`, that its ink spans, measured by
  /// drawing it at `inkScale`. A symbol's frame pads its ink above and below, so the frame's
  /// height alone draws a barline taller than the note. The whole frame if it draws no ink.
  static func inkSpan(of image: NSImage) -> ClosedRange<CGFloat> {
    let whole = 0...image.size.height
    let width = Int((image.size.width * inkScale).rounded(.up))
    let height = Int((image.size.height * inkScale).rounded(.up))
    guard width > 0, height > 0,
      let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: width, pixelsHigh: height, bitsPerSample: 8,
        samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0)
    else { return whole }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    image.draw(in: NSRect(x: 0, y: 0, width: width, height: height))
    NSGraphicsContext.restoreGraphicsState()
    let inked = (0..<height).filter { row in
      (0..<width).contains { (rep.colorAt(x: $0, y: row)?.alphaComponent ?? 0) >= inkOpacity }
    }
    // The bitmap's rows count from the top; the span counts from the bottom.
    guard let top = inked.first, let bottom = inked.last else { return whole }
    return CGFloat(height - 1 - bottom) / inkScale...CGFloat(height - top) / inkScale
  }

  /// The SF Symbol the barline takes its height from: the note the start and the gap draw.
  static let noteSymbol = "music.note"

  /// A final barline in a frame `frameHeight` points tall, its bars spanning `ink` (points
  /// from the frame's bottom), as a template described as `description`: the thin bar and the
  /// thick bar of `FinalBarline`, filled black, so a template keeps only the opacity and the
  /// bar's tint, as the symbols do. Sharing the note's frame and ink, it centers as the note
  /// does and its top and bottom meet the note's.
  static func finalBarline(
    frameHeight: CGFloat, ink: ClosedRange<CGFloat>, description: String
  ) -> NSImage {
    let bars = FinalBarline.bars(height: ink.upperBound - ink.lowerBound)
    let size = NSSize(width: bars.size.width, height: frameHeight)
    let image = NSImage(size: size, flipped: false) { _ in
      NSColor.black.setFill()
      NSBezierPath(rect: bars.thin.offsetBy(dx: 0, dy: ink.lowerBound)).fill()
      NSBezierPath(rect: bars.thick.offsetBy(dx: 0, dy: ink.lowerBound)).fill()
      return true
    }
    image.isTemplate = true
    image.accessibilityDescription = description
    return image
  }

  /// Draw `line` in `slot`: the state symbol at its left when the state has one (paused
  /// only), then the words after it, cut with a tail ellipsis at the slot's end, or the
  /// mark centered in the whole slot. All in black at the line's opacity, so a template
  /// keeps only that opacity and the paused dim falls on the symbols and the words alike.
  static func drawSlot(_ line: BarLine, in slot: NSRect) {
    let alpha = line.dimmed ? dimmedAlpha : 1
    var left = slot.minX
    if let name = line.state.symbolName {
      let state = mark(name, description: line.state.spokenName)
      draw(state, atX: slot.minX, in: slot, alpha: alpha)
      left += state.size.width + stateGap
    }
    switch line.content {
    case .line(let text):
      let words = NSRect(x: left, y: slot.minY, width: slot.maxX - left, height: slot.height)
      (text as NSString).draw(in: words, withAttributes: lineAttributes(alpha: alpha))
    case .mark(let lyricMark):
      drawCentered(pieces(of: lyricMark), in: slot, alpha: alpha)
    }
  }

  /// One piece of a mark: words in the line's font, or a symbol.
  enum MarkPiece {
    case words(String)
    case symbol(NSImage)
  }

  /// The pieces `lyricMark` draws as: the gap's note `LyricMark.gapNotes` times a space
  /// apart, every other mark its image alone (the end's, the final barline).
  static func pieces(of lyricMark: LyricMark) -> [MarkPiece] {
    let symbol = MarkPiece.symbol(markImage(lyricMark))
    guard lyricMark == .gap else { return [symbol] }
    let notes = Array(repeating: [MarkPiece.words(" "), symbol], count: LyricMark.gapNotes)
    return Array(notes.joined().dropFirst())
  }

  /// Draw `pieces` side by side, the row centered in `slot`.
  static func drawCentered(_ pieces: [MarkPiece], in slot: NSRect, alpha: CGFloat) {
    let attributes = lineAttributes(alpha: alpha)
    let widths = pieces.map { width(of: $0, attributes: attributes) }
    var left = slot.midX - widths.reduce(0, +) / 2
    for (piece, width) in zip(pieces, widths) {
      switch piece {
      case .words(let text):
        (text as NSString).draw(at: NSPoint(x: left, y: slot.minY), withAttributes: attributes)
      case .symbol(let image):
        draw(image, atX: left, in: slot, alpha: alpha)
      }
      left += width
    }
  }

  /// How wide `piece` draws with `attributes`.
  static func width(of piece: MarkPiece, attributes: [NSAttributedString.Key: Any]) -> CGFloat {
    switch piece {
    case .words(let text): return (text as NSString).size(withAttributes: attributes).width
    case .symbol(let image): return image.size.width
    }
  }

  /// Draw `image` with its left edge at `left`, centered on `slot`'s height, at `alpha`.
  static func draw(_ image: NSImage, atX left: CGFloat, in slot: NSRect, alpha: CGFloat) {
    let size = image.size
    let rect = NSRect(
      x: left, y: slot.midY - size.height / 2, width: size.width, height: size.height)
    image.draw(in: rect, from: .zero, operation: .sourceOver, fraction: alpha)
  }

  /// The words' attributes: the line's font, cut at the tail, black at `alpha`, so a
  /// template keeps only the opacity.
  static func lineAttributes(alpha: CGFloat) -> [NSAttributedString.Key: Any] {
    let style = NSMutableParagraphStyle()
    style.lineBreakMode = .byTruncatingTail
    return [
      .font: lineFont, .paragraphStyle: style,
      .foregroundColor: NSColor.black.withAlphaComponent(alpha),
    ]
  }
}
