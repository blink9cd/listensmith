import CoreGraphics
import Foundation

/// A mark standing in where no words are current, in the menu bar and the menu's box. Each
/// is drawn as an SF Symbol, never a character: drawn by
/// macOS at menu-bar size, characters borrowed from different fonts came out mismatched.
/// The end mark is the one exception to the symbols: a final barline the live layer draws
/// as a shape of its own, still never a character.
public enum LyricMark: Equatable, Sendable {
  /// Before a song's first line, so a track just begun never reads as ended.
  case start
  /// A wordless line mid-song, and the outro after the last line.
  case gap
  /// The track has ended, as the relay says: never timed from the lyrics.
  case end

  /// How many notes the gap mark draws, a space apart, as the live page's `♪ ♪ ♪` does.
  public static let gapNotes = 3

  /// How the mark is drawn (the gap's `gapNotes` times). The start and the gap are
  /// the live page's notes, so the two match.
  /// The end is a final barline, drawn, since many fonts lack the character.
  public var drawing: MarkDrawing {
    switch self {
    case .start: return .symbol("music.note")
    case .gap: return .symbol("music.note")
    case .end: return .finalBarline
    }
  }

  /// The words an accessibility client reads for the mark.
  public var spokenName: String {
    switch self {
    case .start: return "intro"
    case .gap: return "instrumental"
    case .end: return "end"
    }
  }
}

/// How a mark is drawn: an SF Symbol by name, or the final barline the live layer draws itself.
public enum MarkDrawing: Equatable, Sendable {
  /// The SF Symbol of this name.
  case symbol(String)
  /// A final barline (U+1D102 in music notation): a thin bar, a gap, a thick bar.
  case finalBarline
}

/// The final barline's shape, in points, scaled to the height of the marks beside it, so the
/// menu bar and the box draw the same mark at their own sizes. Each part is a share of the
/// height rounded to a whole point, with a floor, so the bars stay crisp and visible small.
public enum FinalBarline {
  /// The thin bar's width as a share of the height.
  public static let thinShare: CGFloat = 0.1
  /// The gap's width as a share of the height.
  public static let gapShare: CGFloat = 0.2
  /// The thick bar's width as a share of the height.
  public static let thickShare: CGFloat = 0.3
  /// The narrowest the thin bar draws, in points.
  public static let thinFloor: CGFloat = 1
  /// The narrowest the gap draws, in points.
  public static let gapFloor: CGFloat = 1
  /// The narrowest the thick bar draws, in points: wider than the thin bar's floor, so the
  /// two never read alike.
  public static let thickFloor: CGFloat = 2

  /// The two bars of a barline `height` tall, left to right from the origin, and the size
  /// they fill.
  public struct Bars: Equatable, Sendable {
    /// The thin bar, at the left.
    public let thin: CGRect
    /// The thick bar, after the gap.
    public let thick: CGRect
    /// The whole mark: from the thin bar's left to the thick bar's right, the full height.
    public var size: CGSize { CGSize(width: thick.maxX, height: thick.height) }
  }

  /// `share` of `height`, rounded to a whole point, at least `floor`.
  static func part(_ share: CGFloat, of height: CGFloat, floor: CGFloat) -> CGFloat {
    max((share * height).rounded(), floor)
  }

  /// The bars of a barline `height` tall.
  public static func bars(height: CGFloat) -> Bars {
    let thin = part(thinShare, of: height, floor: thinFloor)
    let gap = part(gapShare, of: height, floor: gapFloor)
    let thick = part(thickShare, of: height, floor: thickFloor)
    return Bars(
      thin: CGRect(x: 0, y: 0, width: thin, height: height),
      thick: CGRect(x: thin + gap, y: 0, width: thick, height: height))
  }

  /// How wide a barline `height` tall draws.
  public static func width(height: CGFloat) -> CGFloat {
    bars(height: height).size.width
  }
}

/// What a lyrics position shows: a line's words, or a mark where there are none.
public enum LyricContent: Equatable, Sendable {
  /// A line with words, as the bar or the box shows them.
  case line(String)
  /// A mark in place of words.
  case mark(LyricMark)

  /// The words an accessibility client reads: the line itself, or the mark's name.
  public var spokenText: String {
    switch self {
    case .line(let text): return text
    case .mark(let mark): return mark.spokenName
    }
  }
}

/// The menu bar line's state symbol: play while the track plays, pause while it is held
/// still.
public enum BarPlayState: Equatable, Sendable {
  /// The track is playing.
  case playing
  /// The track is paused, or its view is stale: held still either way.
  case paused

  /// The SF Symbol leading the bar's slot, or nil for none: playing shows no symbol, since the
  /// play symbol was tried there and dropped.
  public var symbolName: String? {
    switch self {
    case .playing: return nil
    case .paused: return "pause.fill"
    }
  }

  /// The words an accessibility client reads for the state.
  public var spokenName: String {
    switch self {
    case .playing: return "playing"
    case .paused: return "paused"
    }
  }
}
