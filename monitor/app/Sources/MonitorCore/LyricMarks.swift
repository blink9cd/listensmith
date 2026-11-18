import Foundation

/// A mark standing in where no words are current, in the menu bar and the menu's box. Each
/// is drawn as an SF Symbol, never a character: drawn by
/// macOS at menu-bar size, characters borrowed from different fonts came out mismatched.
public enum LyricMark: Equatable, Sendable {
  /// Before a song's first line, so a track just begun never reads as ended.
  case start
  /// A wordless line mid-song.
  case gap
  /// After the last line.
  case end

  /// How many notes the gap mark draws, a space apart, as the live page's `♪ ♪ ♪` does.
  public static let gapNotes = 3

  /// The SF Symbol drawn for the mark (the gap's `gapNotes` times). The start and the gap are
  /// the live page's notes, so the two match.
  public var symbolName: String {
    switch self {
    case .start: return "music.note"
    case .gap: return "music.note"
    case .end: return "stop.fill"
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
