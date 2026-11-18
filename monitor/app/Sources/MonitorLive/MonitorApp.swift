// The app: a menu-bar extra in the window style, and its glyph.
//
// Excluded from coverage as a real-host seam: SwiftUI and AppKit only.
import AppKit
import MonitorCore
import SwiftUI

/// Listensmith Monitor: one menu-bar extra, and no window until Show Full Status opens one.
public struct MonitorApp: App {
  @StateObject private var state = AppState.live()

  /// The app, its state made and started on first use.
  public init() {}

  /// One menu-bar extra in the window style, its label the glyph, redrawn on each change.
  public var body: some Scene {
    MenuBarExtra {
      MenuView(state: state)
    } label: {
      // The id reads `revision`, tying the label to every change the controller reports.
      Image(nsImage: Glyph.image(for: state.controller.menu()))
        .id(state.revision)
    }
    .menuBarExtraStyle(.window)
  }
}

/// The menu-bar glyph: the SF Symbol as a template image, its center filled while a track
/// plays and hollow otherwise, with an orange dot overlaid when something needs attention.
/// Both can show at once, and the current lyric line may follow them when switched on. A
/// placeholder for an icon of its own.
enum Glyph {
  /// The symbols (no binary enters the repository: the glyph is an SF Symbol): a filled
  /// center while playing, a hollow one otherwise.
  static let playingSymbol = "smallcircle.filled.circle"
  static let quietSymbol = "smallcircle.circle"
  /// The symbol's point size in the menu bar.
  static let pointSize: CGFloat = 15
  /// The dot's share of the glyph's side.
  static let dotShare: CGFloat = 0.42

  /// The space between the glyph and the lyric line, in points.
  static let lineGap: CGFloat = 4
  /// The widest the lyric line draws, in points; a longer line is cut with an ellipsis.
  static let lineMaxWidth: CGFloat = 240
  /// The lyric line's opacity while it is dimmed (the track is held still).
  static let dimmedAlpha: CGFloat = 0.5

  /// The glyph for `model`: filled while playing, with the dot when it needs attention, and
  /// followed by the lyric line when the model has one.
  static func image(for model: MenuModel) -> NSImage {
    let name = model.playing ? playingSymbol : quietSymbol
    if let line = model.barLine { return labeled(name, line: line, attention: model.attention) }
    let symbol = template(name)
    guard model.attention else { return symbol }
    let size = symbol.size
    let image = NSImage(size: size, flipped: false) { rect in
      // Drawn at display time, so the label color follows the menu bar's appearance.
      let base = Glyph.template(name)
      base.draw(in: rect)
      NSColor.labelColor.set()
      rect.fill(using: .sourceAtop)
      let side = rect.width * Glyph.dotShare
      NSColor.systemOrange.setFill()
      NSBezierPath(ovalIn: NSRect(x: rect.maxX - side, y: rect.minY, width: side, height: side))
        .fill()
      return true
    }
    image.isTemplate = false
    image.accessibilityDescription = "\(Layout.displayName): needs attention"
    return image
  }

  /// One image of the symbol `name`, a gap, and `line` in its fixed slot (`BarLabel.swift`).
  /// A template the menu bar tints, unless `attention` adds the dot: then drawn in the label
  /// color, as the bare glyph with its dot is.
  ///
  /// The size never depends on the line: the slot is always `lineMaxWidth` wide and the
  /// font's own line height tall, so the menu bar does not jump as lines change: one fixed
  /// slot, never resized between lines or tracks.
  static func labeled(_ name: String, line: BarLine, attention: Bool) -> NSImage {
    let glyph = template(name).size
    let font = lineFont
    let lineHeight = (font.ascender - font.descender + font.leading).rounded(.up)
    let size = NSSize(
      width: glyph.width + lineGap + lineMaxWidth, height: max(glyph.height, lineHeight))
    let image = NSImage(size: size, flipped: false) { rect in
      // Drawn at display time, so the label color follows the menu bar's appearance.
      let glyphRect = NSRect(
        x: rect.minX, y: rect.midY - glyph.height / 2, width: glyph.width, height: glyph.height)
      Glyph.template(name).draw(in: glyphRect)
      let slot = NSRect(
        x: glyphRect.maxX + Glyph.lineGap, y: rect.midY - lineHeight / 2,
        width: Glyph.lineMaxWidth, height: lineHeight)
      Glyph.drawSlot(line, in: slot)
      if attention { Glyph.tintAndDot(rect, glyph: glyphRect) }
      return true
    }
    image.isTemplate = !attention
    let suffix = attention ? ", needs attention" : ""
    image.accessibilityDescription = "\(Layout.displayName): \(line.spokenText)\(suffix)"
    return image
  }

  /// Paint what is drawn in `rect` the label color, keeping its opacity, then the orange
  /// dot at the corner of the `glyph`'s own rectangle.
  static func tintAndDot(_ rect: NSRect, glyph: NSRect) {
    NSColor.labelColor.set()
    rect.fill(using: .sourceAtop)
    let side = glyph.width * dotShare
    NSColor.systemOrange.setFill()
    NSBezierPath(ovalIn: NSRect(x: glyph.maxX - side, y: glyph.minY, width: side, height: side))
      .fill()
  }

  /// The symbol `name` as a template image, which the menu bar tints.
  static func template(_ name: String) -> NSImage {
    let configuration = NSImage.SymbolConfiguration(pointSize: pointSize, weight: .regular)
    let image =
      NSImage(systemSymbolName: name, accessibilityDescription: Layout.displayName)?
      .withSymbolConfiguration(configuration) ?? NSImage()
    image.isTemplate = true
    return image
  }
}
