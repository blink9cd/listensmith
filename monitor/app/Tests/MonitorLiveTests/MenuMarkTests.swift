import AppKit
import Testing

@testable import MonitorLive

/// The menu-bar cut of the family mark: its size, its solid hammer, its dimming guitar.
@MainActor
struct MenuMarkTests {
  /// The render scale every check reads the image at.
  private let scale: CGFloat = 4

  /// The image's alpha at `point` (image coordinates, y down), rendered at 4x.
  private func alpha(_ image: NSImage, at point: CGPoint) -> CGFloat {
    let rep = render(image)
    return rep.colorAt(x: Int(point.x * scale), y: Int(point.y * scale))?.alphaComponent ?? 0
  }

  /// The image drawn into a bitmap at 4x.
  private func render(_ image: NSImage) -> NSBitmapImageRep {
    let side = Int(image.size.width * scale)
    guard
      let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: side, pixelsHigh: side, bitsPerSample: 8,
        samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0)
    else { fatalError("a bitmap of the mark's size") }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    image.draw(in: NSRect(x: 0, y: 0, width: side, height: side))
    NSGraphicsContext.restoreGraphicsState()
    return rep
  }

  /// The opacity above which a pixel counts as ink.
  private let inkAlpha: CGFloat = 0.5

  /// The box, in points, holding every pixel of `image` more than half opaque.
  private func inkBox(_ image: NSImage) -> CGRect {
    let rep = render(image)
    var (minX, minY, maxX, maxY) = (Int.max, Int.max, Int.min, Int.min)
    for row in 0..<rep.pixelsHigh {
      for col in 0..<rep.pixelsWide
      where (rep.colorAt(x: col, y: row)?.alphaComponent ?? 0) > inkAlpha {
        (minX, minY) = (min(minX, col), min(minY, row))
        (maxX, maxY) = (max(maxX, col), max(maxY, row))
      }
    }
    guard minX <= maxX else { return .null }
    return CGRect(
      x: CGFloat(minX) / scale, y: CGFloat(minY) / scale,
      width: CGFloat(maxX - minX + 1) / scale, height: CGFloat(maxY - minY + 1) / scale)
  }

  /// The least share of the side the ink's larger dimension spans: neighboring menu-bar
  /// icons fill nearly their whole box.
  private let minimumFill: CGFloat = 0.85
  /// How far, in points, the ink's center may sit from the image's.
  private let centerTolerance: CGFloat = 1

  /// The mark fills its image as its neighbors do, centered on both axes.
  @Test func theInkFillsTheImageCentered() {
    let ink = inkBox(MenuMark.image(playing: true))
    #expect(max(ink.width, ink.height) >= minimumFill * MenuMark.side)
    #expect(abs(ink.midX - MenuMark.side / 2) <= centerTolerance)
    #expect(abs(ink.midY - MenuMark.side / 2) <= centerTolerance)
  }

  /// How far, in points, the measured span may differ from `inkFill` of the side: the
  /// half-opaque threshold trims an antialiased edge, and the box snaps to 4x pixels.
  private let spanTolerance: CGFloat = 0.5

  /// The extent the scale derives from is the drawn ink's, neither loose nor clipped: the
  /// rendered span is the share `inkFill` names.
  @Test func theInkSpansTheNamedShare() {
    let ink = inkBox(MenuMark.image(playing: true))
    let span = max(ink.width, ink.height)
    #expect(abs(span - MenuMark.inkFill * MenuMark.side) <= spanTolerance)
  }

  @Test func isATemplateOfTheMenuBarSize() {
    for playing in [true, false] {
      let image = MenuMark.image(playing: playing)
      #expect(image.isTemplate)
      #expect(image.size == NSSize(width: MenuMark.side, height: MenuMark.side))
    }
  }

  @Test func theHammerHeadIsSolidEitherWay() {
    let head = MenuMark.point(
      CGPoint(x: -15, y: -275), tilt: -MenuMark.tiltDegrees, side: MenuMark.side)
    for playing in [true, false] {
      #expect(alpha(MenuMark.image(playing: playing), at: head) > 0.9)
    }
  }

  @Test func onlyTheGuitarDimsWhenQuiet() {
    let headstock = MenuMark.point(
      CGPoint(x: 0, y: -300), tilt: MenuMark.tiltDegrees, side: MenuMark.side)
    #expect(alpha(MenuMark.image(playing: true), at: headstock) > 0.9)
    let quiet = alpha(MenuMark.image(playing: false), at: headstock)
    #expect(abs(quiet - MenuMark.quietGuitarAlpha) < 0.1)
  }

  /// A point on the guitar's neck beside the handle: inside the channel (95 units either side
  /// of the handle's axis) but outside the handle (56), and on the neck, whose axis crosses
  /// the handle's at 84 degrees, so it lies under 8 units off the neck's axis.
  private func channelPoint() -> CGPoint {
    MenuMark.point(
      CGPoint(x: channelSample, y: 0), tilt: -MenuMark.tiltDegrees, side: MenuMark.side)
  }

  /// Midway between the handle's edge and the channel's, so a 4x pixel (about 19 units of
  /// the drawing) sits in the gap.
  private let channelSample: CGFloat = 75
  /// The opacity below which a pixel counts as blank. Not zero: the handle's antialiased
  /// edge, one pixel away, leaves a trace of a couple of 255ths here, while the uncut neck
  /// reads 0.5 or more.
  private let blank: CGFloat = 0.05

  /// The channel cuts the guitar where it passes under the handle, so the tools cross with
  /// a gap.
  @Test func theChannelCutsTheGuitarBesideTheHandle() {
    for playing in [true, false] {
      #expect(alpha(MenuMark.image(playing: playing), at: channelPoint()) < blank)
    }
  }

  @Test func theCornersAreEmpty() {
    #expect(alpha(MenuMark.image(playing: true), at: CGPoint(x: 0.5, y: 0.5)) == 0)
  }
}
