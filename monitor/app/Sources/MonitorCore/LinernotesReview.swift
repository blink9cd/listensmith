import Foundation
import struct MenubarKitCore.Command

/// Why decoding `linernotes review --json` failed.
public enum LinernotesReviewError: Error, Equatable, Sendable {
  /// The output was not valid review JSON.
  case malformed
  /// The JSON declared an unsupported format version.
  case unsupportedFormat(Int)
}

/// One candidate MusicBrainz artist for an unsure artist in review.
public struct ReviewArtistCandidate: Codable, Equatable, Sendable, Identifiable {
  /// MusicBrainz artist UUID.
  public let mbid: String
  /// Candidate artist name.
  public let name: String
  /// Optional MusicBrainz disambiguation comment.
  public let disambiguation: String
  /// Local album titles that matched this candidate.
  public let matchedAlbums: [String]

  /// Stable identifier for SwiftUI lists.
  public var id: String { mbid }

  enum CodingKeys: String, CodingKey {
    case mbid, name, disambiguation
    case matchedAlbums = "matched_albums"
  }
}

/// One unsure artist awaiting a listener ruling.
public struct ReviewArtist: Codable, Equatable, Sendable, Identifiable {
  /// Normalized artist key.
  public let key: String
  /// Display artist name.
  public let name: String
  /// Why the artist went to review.
  public let reason: String
  /// Candidate MusicBrainz artists.
  public let candidates: [ReviewArtistCandidate]

  /// Stable identifier for SwiftUI lists.
  public var id: String { key }
}

/// One missed cover awaiting a listener image override.
public struct ReviewCover: Codable, Equatable, Sendable, Identifiable {
  /// Cover key (`catalog-<digits>` or `album-<16 hex>`).
  public let key: String
  /// Artist name, if known.
  public let artist: String?
  /// Album name, if known.
  public let album: String?
  /// Why no cover was found.
  public let reason: String

  /// Stable identifier for SwiftUI lists.
  public var id: String { key }
}

/// One candidate MusicBrainz release group or recording for an album or song in review.
public struct ReviewNoteCandidate: Codable, Equatable, Sendable, Identifiable {
  /// MusicBrainz UUID.
  public let mbid: String
  /// Human-readable candidate label.
  public let label: String

  /// Stable identifier for SwiftUI lists.
  public var id: String { mbid }
}

/// One unsure album awaiting a listener ruling.
public struct ReviewAlbum: Codable, Equatable, Sendable, Identifiable {
  /// Album key.
  public let key: String
  /// Artist name.
  public let artist: String
  /// Album title.
  public let album: String
  /// Why the album went to review.
  public let reason: String
  /// Candidate MusicBrainz release groups.
  public let candidates: [ReviewNoteCandidate]

  /// Stable identifier for SwiftUI lists.
  public var id: String { key }
}

/// One unsure song awaiting a listener ruling.
public struct ReviewSong: Codable, Equatable, Sendable, Identifiable {
  /// Song key.
  public let key: String
  /// Artist name.
  public let artist: String
  /// Song title.
  public let title: String
  /// Optional album title.
  public let album: String?
  /// Why the song went to review.
  public let reason: String
  /// Candidate MusicBrainz recordings.
  public let candidates: [ReviewNoteCandidate]

  /// Stable identifier for SwiftUI lists.
  public var id: String { key }
}

/// Structured output of `linernotes review --json`.
public struct LinernotesReviewSnapshot: Codable, Equatable, Sendable {
  /// Supported payload format version.
  public static let supportedFormat = 1

  /// Payload format version.
  public let format: Int
  /// Pending artist reviews.
  public let artists: [ReviewArtist]
  /// Pending missed covers.
  public let covers: [ReviewCover]
  /// Pending album reviews.
  public let albums: [ReviewAlbum]
  /// Pending song reviews.
  public let songs: [ReviewSong]

  /// Whether there are no pending review items in any category.
  public var isEmpty: Bool {
    artists.isEmpty && covers.isEmpty && albums.isEmpty && songs.isEmpty
  }

  /// Return a copy containing only items matching `query` (case-insensitive); returns `self`
  /// when `query` is blank.
  public func filtered(by query: String) -> LinernotesReviewSnapshot {
    let needle = query.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !needle.isEmpty else { return self }
    return LinernotesReviewSnapshot(
      format: format,
      artists: artists.filter { artist in
        artist.name.localizedCaseInsensitiveContains(needle)
          || artist.reason.localizedCaseInsensitiveContains(needle)
          || artist.candidates.contains {
            $0.name.localizedCaseInsensitiveContains(needle)
              || $0.disambiguation.localizedCaseInsensitiveContains(needle)
          }
      },
      covers: covers.filter { cover in
        (cover.artist?.localizedCaseInsensitiveContains(needle) ?? false)
          || (cover.album?.localizedCaseInsensitiveContains(needle) ?? false)
          || cover.key.localizedCaseInsensitiveContains(needle)
          || cover.reason.localizedCaseInsensitiveContains(needle)
      },
      albums: albums.filter { album in
        album.artist.localizedCaseInsensitiveContains(needle)
          || album.album.localizedCaseInsensitiveContains(needle)
          || album.reason.localizedCaseInsensitiveContains(needle)
          || album.candidates.contains { $0.label.localizedCaseInsensitiveContains(needle) }
      },
      songs: songs.filter { song in
        song.artist.localizedCaseInsensitiveContains(needle)
          || song.title.localizedCaseInsensitiveContains(needle)
          || (song.album?.localizedCaseInsensitiveContains(needle) ?? false)
          || song.reason.localizedCaseInsensitiveContains(needle)
          || song.candidates.contains { $0.label.localizedCaseInsensitiveContains(needle) }
      })
  }

  /// Decode and validate a `linernotes review --json` payload.
  public static func decode(
    _ data: Data
  ) throws(LinernotesReviewError) -> LinernotesReviewSnapshot {
    guard let decoded = try? JSONDecoder().decode(LinernotesReviewSnapshot.self, from: data) else {
      throw .malformed
    }
    guard decoded.format == supportedFormat else {
      throw .unsupportedFormat(decoded.format)
    }
    return decoded
  }
}

/// Entity path segment for MusicBrainz web links.
public enum MusicBrainzEntityKind: String, Sendable {
  /// Artist page (`/artist/<mbid>`).
  case artist
  /// Release group (album) page (`/release-group/<mbid>`).
  case releaseGroup = "release-group"
  /// Recording (song) page (`/recording/<mbid>`).
  case recording
}

/// Pure presentation helpers for the Liner Notes review queue.
public enum LinernotesReviewDisplay {
  /// User-friendly banner explaining what the Review Queue is and how actions work.
  public static let queueExplanation =
    "These items couldn't be matched automatically to MusicBrainz (no album overlap). "
    + "Pick the right entry to fetch bio & artwork, or click Skip to dismiss. "
    + "Leaving items here never affects playback."

  /// Build a MusicBrainz web URL for `mbid` under `kind`, or nil if `mbid` is blank or invalid.
  public static func musicBrainzURL(kind: MusicBrainzEntityKind, mbid: String) -> URL? {
    let trimmed = mbid.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty,
      trimmed.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-") })
    else { return nil }
    return URL(string: "https://musicbrainz.org/\(kind.rawValue)/\(trimmed)")
  }

  /// Reword raw `linernotes review` reasons into natural singular/plural text.
  public static func formatReason(_ raw: String, candidateCount: Int) -> String {
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    if let parsed = parseAlbumMatchReason(trimmed) {
      if parsed.candidates == 0 {
        return "no matches found"
      }
      let word = parsed.candidates == 1 ? "possible match" : "possible matches"
      if parsed.matched == 0 {
        return "\(parsed.candidates) \(word) · couldn't confirm by album"
      }
      return "\(parsed.candidates) \(word) · \(parsed.matched) matched an album"
    }
    if trimmed.isEmpty {
      if candidateCount == 0 { return "no matches found" }
      let word = candidateCount == 1 ? "possible match" : "possible matches"
      return "\(candidateCount) \(word)"
    }
    return trimmed.replacingOccurrences(of: "1 candidates", with: "1 candidate")
  }

  /// Parse `"<N> candidates, <M> matched an album"` (or singular `"candidate"`).
  private static func parseAlbumMatchReason(_ text: String) -> (candidates: Int, matched: Int)? {
    let parts = text.split(separator: ",", maxSplits: 1)
    guard parts.count == 2 else { return nil }
    let left = parts[0].trimmingCharacters(in: .whitespaces)
    let right = parts[1].trimmingCharacters(in: .whitespaces)
    guard right.hasSuffix(" matched an album"),
      let matched = Int(right.dropLast(" matched an album".count))
    else { return nil }
    let leftSuffix = left.hasSuffix(" candidates") ? " candidates" : " candidate"
    guard left.hasSuffix(leftSuffix),
      let candidates = Int(left.dropLast(leftSuffix.count))
    else { return nil }
    return (candidates, matched)
  }
}

extension MonitorSettings {
  /// Command that fetches the structured pending review queue from `linernotes`.
  public func linernotesReviewCommand() -> Command {
    Command(
      executable: python,
      arguments: [listensmith, "linernotes", "review", "--json"],
      timeoutSeconds: LinernotesOverrideCommands.timeoutSeconds)
  }
}
