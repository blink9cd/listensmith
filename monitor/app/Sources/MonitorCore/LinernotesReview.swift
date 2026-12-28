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

extension MonitorSettings {
  /// Command that fetches the structured pending review queue from `linernotes`.
  public func linernotesReviewCommand() -> Command {
    Command(
      executable: python,
      arguments: [listensmith, "linernotes", "review", "--json"],
      timeoutSeconds: LinernotesOverrideCommands.timeoutSeconds)
  }
}
