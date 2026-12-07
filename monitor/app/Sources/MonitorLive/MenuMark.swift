// The Monitor's menu-bar mark, drawn in code.
//
// Excluded from coverage as a real-host seam: AppKit drawing only.
import AppKit
import MonitorCore

/// The menu-bar cut of the family mark: a chunky hammer crossed with a guitar head, no
/// frets, dots or keys, drawn in code on a 1024 grid so no image enters the repository. A
/// template image, so macOS colors it for a light or dark bar. Quiet dims only the guitar.
enum MenuMark {
  /// The image's side in points, the menu bar's icon height.
  static let side: CGFloat = 18
  /// The quiet guitar's opacity, set by eye.
  static let quietGuitarAlpha: CGFloat = 0.35
  /// Each tool's tilt from upright, in degrees: the guitar turns by it, the hammer against it.
  static let tiltDegrees: CGFloat = 42
  /// The share of the image's side the ink's larger dimension spans. It matches the fill of
  /// the neighboring menu-bar icons, which run nearly edge to edge.
  static let inkFill: CGFloat = 0.9
  /// Stroke widths on the grid: the hammer's handle, the guitar's neck, the channel.
  static let handleWidth: CGFloat = 112
  static let neckWidth: CGFloat = 104
  static let channelWidth: CGFloat = 190

  /// The mark's ink on the grid, both tools tilted: the box the image scales to fit.
  static let inkExtent: CGRect = tilted(hammerShapes(), by: -tiltDegrees)
    .union(tilted(guitarShapes(), by: tiltDegrees))

  /// The mark as a template image: everything opaque while `playing`, the guitar faded
  /// to `quietGuitarAlpha` otherwise.
  static func image(playing: Bool) -> NSImage {
    // Flipped, so the grid's coordinates (y down, as SVG has them) draw as is.
    let image = NSImage(size: NSSize(width: side, height: side), flipped: true) { rect in
      guard let context = NSGraphicsContext.current else { return false }
      context.saveGraphicsState()
      defer { context.restoreGraphicsState() }
      context.cgContext.concatenate(placement(side: rect.width))
      // The mark's own layer, so the channel's clear erases only the guitar, never what the
      // image is drawn over.
      context.cgContext.beginTransparencyLayer(auxiliaryInfo: nil)
      defer { context.cgContext.endTransparencyLayer() }
      inFrame(tiltDegrees) { drawGuitar(alpha: playing ? 1 : quietGuitarAlpha) }
      inFrame(-tiltDegrees) {
        // The channel erases the guitar under the handle, so the tools cross with a gap.
        context.compositingOperation = .clear
        fill(channel())
        context.compositingOperation = .sourceOver
        NSColor.black.set()
        hammerShapes().forEach(fill)
      }
      return true
    }
    image.isTemplate = true
    image.accessibilityDescription = Layout.displayName
    return image
  }

  /// Where `upright`, a point in a tool's upright frame, lands in the image after the tool's
  /// tilt.
  static func point(_ upright: CGPoint, tilt: CGFloat, side: CGFloat) -> CGPoint {
    upright.applying(rotation(tilt)).applying(placement(side: side))
  }

  /// From the grid to an image `side` points wide: the ink's larger dimension spans
  /// `inkFill` of the side, and the ink's center sits on the image's.
  static func placement(side: CGFloat) -> CGAffineTransform {
    let scale = inkFill * side / max(inkExtent.width, inkExtent.height)
    return CGAffineTransform(translationX: side / 2, y: side / 2)
      .scaledBy(x: scale, y: scale)
      .translatedBy(x: -inkExtent.midX, y: -inkExtent.midY)
  }

  /// A turn by `degrees`, the same one a tool's frame takes when drawn.
  private static func rotation(_ degrees: CGFloat) -> CGAffineTransform {
    CGAffineTransform(rotationAngle: degrees * .pi / 180)
  }

  /// The box holding `shapes` once turned by `degrees`: the tight box of each outline, not
  /// of its curves' control points.
  private static func tilted(_ shapes: [CGPath], by degrees: CGFloat) -> CGRect {
    var turn = rotation(degrees)
    return shapes.compactMap { $0.copy(using: &turn) }.map(\.boundingBoxOfPath)
      .reduce(CGRect.null) { $0.union($1) }
  }

  /// Run `draw` in a tool's upright frame, turned by `degrees`.
  private static func inFrame(_ degrees: CGFloat, _ draw: () -> Void) {
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current?.cgContext.concatenate(rotation(degrees))
    draw()
    NSGraphicsContext.restoreGraphicsState()
  }

  /// Fill `shape` in the current color and compositing operation.
  private static func fill(_ shape: CGPath) {
    NSBezierPath(cgPath: shape).fill()
  }

  /// The outline of a round-capped straight stroke `width` wide.
  private static func stroke(from start: CGPoint, to end: CGPoint, width: CGFloat) -> CGPath {
    let line = CGMutablePath()
    line.move(to: start)
    line.addLine(to: end)
    return line.copy(strokingWithWidth: width, lineCap: .round, lineJoin: .round, miterLimit: 1)
  }

  /// The gap cut around the hammer's handle, in the hammer's upright frame.
  private static func channel() -> CGPath {
    stroke(from: CGPoint(x: 0, y: -220), to: CGPoint(x: 0, y: 330), width: channelWidth)
  }

  /// The hammer, upright: a beveled head across the top of its handle.
  private static func hammerShapes() -> [CGPath] {
    let head = CGMutablePath()
    head.addLines(between: [
      CGPoint(x: -200, y: -340), CGPoint(x: 50, y: -340), CGPoint(x: 170, y: -300),
      CGPoint(x: 170, y: -250), CGPoint(x: 50, y: -210), CGPoint(x: -200, y: -210),
    ])
    head.closeSubpath()
    let handle = stroke(from: CGPoint(x: 0, y: -220), to: CGPoint(x: 0, y: 330), width: handleWidth)
    return [head, handle]
  }

  /// The guitar, upright: a headstock with two tuner nubs a side, on a plain neck.
  private static func guitarShapes() -> [CGPath] {
    let headstock = CGMutablePath()
    headstock.move(to: CGPoint(x: -62, y: -205))
    headstock.addLine(to: CGPoint(x: -90, y: -340))
    headstock.addQuadCurve(to: CGPoint(x: 0, y: -356), control: CGPoint(x: -46, y: -372))
    headstock.addQuadCurve(to: CGPoint(x: 90, y: -340), control: CGPoint(x: 46, y: -372))
    headstock.addLine(to: CGPoint(x: 62, y: -205))
    headstock.closeSubpath()
    // The four tuner nubs, two a side, each by its top-left corner.
    let nubs = [(-140.0, -330.0), (70.0, -330.0), (-140.0, -262.0), (70.0, -262.0)].map {
      left, top in
      CGPath(
        roundedRect: CGRect(x: left, y: top, width: 70, height: 46), cornerWidth: 20,
        cornerHeight: 20, transform: nil)
    }
    let neck = stroke(from: CGPoint(x: 0, y: -215), to: CGPoint(x: 0, y: 330), width: neckWidth)
    return [headstock] + nubs + [neck]
  }

  /// The guitar, upright and faded to `alpha`.
  private static func drawGuitar(alpha: CGFloat) {
    guard let context = NSGraphicsContext.current?.cgContext else { return }
    // One transparency layer, faded as a whole: the pieces overlap, and fading each
    // piece on its own would darken every overlap.
    context.setAlpha(alpha)
    context.beginTransparencyLayer(auxiliaryInfo: nil)
    defer { context.endTransparencyLayer() }
    NSColor.black.set()
    guitarShapes().forEach(fill)
  }
}
