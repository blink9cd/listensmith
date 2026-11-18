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
  /// apart, every other mark its symbol alone.
  static func pieces(of lyricMark: LyricMark) -> [MarkPiece] {
    let symbol = MarkPiece.symbol(mark(lyricMark.symbolName, description: lyricMark.spokenName))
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
