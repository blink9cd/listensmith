import Foundation

/// The kind of item Spotify reported in a playback snapshot.
public enum TrackKind: String, Codable, Equatable, Sendable {
  /// A Spotify catalog music track (`spotify:track:<id>`).
  case track
  /// A Spotify podcast episode (`spotify:episode:<id>`).
  case episode
  /// A local audio file played inside Spotify (`spotify:local:...`).
  case local
  /// A Spotify advertisement (`spotify:ad:...`).
  case advertisement = "ad"
}

/// The playback state reported by Spotify.
public enum PlayerState: String, Codable, Equatable, Sendable {
  case playing
  case paused
  case stopped

  /// Parses Spotify's state string case-insensitively (`Playing`, `Paused`, `Stopped`).
  public static func parse(_ raw: String) -> PlayerState? {
    PlayerState(rawValue: raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
  }
}

/// Reason a Spotify notification or AppleScript payload was dropped instead of parsed.
public enum DroppedNoticeReason: String, Error, Equatable, Sendable {
  /// The `Player State` field was missing or empty.
  case missingPlayerState
  /// The `Player State` value was not `Playing`, `Paused`, or `Stopped`.
  case unknownPlayerState
  /// A playing or paused snapshot had an empty or unrecognized `Track ID`.
  case missingTrackId
  /// A non-ad snapshot had an empty track or episode title.
  case emptyTitle
  /// A non-ad snapshot had an empty artist (and, for episodes, an empty show/album fallback).
  case emptyArtist
  /// The raw AppleScript payload did not have the expected field count.
  case malformedPayload
}

/// Normalized snapshot of what Spotify is playing at a point in time.
public struct TrackSnapshot: Codable, Equatable, Sendable {
  public var kind: TrackKind
  public var trackId: String
  public var title: String
  public var artist: String
  public var album: String?
  public var albumArtist: String?
  public var durationSeconds: Double?
  public var positionSeconds: Double?
  public var state: PlayerState
  public var artworkUrl: String?
  public var spotifyUrl: String?
  public var trackNumber: Int?
  public var discNumber: Int?

  public init(
    kind: TrackKind,
    trackId: String,
    title: String,
    artist: String,
    album: String? = nil,
    albumArtist: String? = nil,
    durationSeconds: Double? = nil,
    positionSeconds: Double? = nil,
    state: PlayerState,
    artworkUrl: String? = nil,
    spotifyUrl: String? = nil,
    trackNumber: Int? = nil,
    discNumber: Int? = nil
  ) {
    self.kind = kind
    self.trackId = trackId
    self.title = title
    self.artist = artist
    self.album = album
    self.albumArtist = albumArtist
    self.durationSeconds = durationSeconds
    self.positionSeconds = positionSeconds
    self.state = state
    self.artworkUrl = artworkUrl
    self.spotifyUrl = spotifyUrl
    self.trackNumber = trackNumber
    self.discNumber = discNumber
  }
}

/// A finished listen (or pause-split piece of a listen) ready to serialize into a `single` record.
public struct ClosedPlay: Codable, Equatable, Sendable {
  public var snapshot: TrackSnapshot
  /// Unique play identifier (UUID); lowercased on serialization.
  public var playId: String
  /// Piece number within a pause-split play (`1...999`).
  public var piece: Int
  /// When this piece began, in Unix seconds.
  public var startedAt: Double
  /// Seconds of audio heard during this piece.
  public var heardSeconds: Double

  public init(
    snapshot: TrackSnapshot,
    playId: String,
    piece: Int = 1,
    startedAt: Double,
    heardSeconds: Double
  ) {
    self.snapshot = snapshot
    self.playId = playId
    self.piece = piece
    self.startedAt = startedAt
    self.heardSeconds = heardSeconds
  }
}

/// A live playback update ready to serialize into a `playing_now` record.
public struct NowPlayingEvent: Codable, Equatable, Sendable {
  public var snapshot: TrackSnapshot
  /// Active play identifier (UUID), if a play is currently open.
  public var playId: String?
  /// Current player state (`playing`, `paused`, or `stopped`).
  public var state: PlayerState
  /// Playback position in seconds at `measuredAt`.
  public var positionSeconds: Double
  /// Unix timestamp (seconds) when `positionSeconds` was observed.
  public var measuredAt: Double

  public init(
    snapshot: TrackSnapshot,
    playId: String? = nil,
    state: PlayerState,
    positionSeconds: Double,
    measuredAt: Double
  ) {
    self.snapshot = snapshot
    self.playId = playId
    self.state = state
    self.positionSeconds = positionSeconds
    self.measuredAt = measuredAt
  }
}

/// Shared classification and validation rules for both `NoticeParser` and `AppleScriptParser`.
enum SnapshotValidator {
  static let adPrefix = "spotify:ad:"
  static let trackPrefix = "spotify:track:"
  static let episodePrefix = "spotify:episode:"
  static let localPrefix = "spotify:local:"

  /// Raw fields extracted from either a notification dictionary or an AppleScript reply.
  struct RawFields {
    var state: PlayerState
    var trackId: String
    var title: String
    var artist: String
    var album: String?
    var albumArtist: String?
    var durationSeconds: Double?
    var positionSeconds: Double?
    var artworkUrl: String?
    var spotifyUrl: String?
    var trackNumber: Int?
    var discNumber: Int?
  }

  /// Classifies and validates raw fields into a `TrackSnapshot` or a `DroppedNoticeReason`.
  static func validate(_ raw: RawFields) -> Result<TrackSnapshot, DroppedNoticeReason> {
    let trackId = raw.trackId.trimmingCharacters(in: .whitespacesAndNewlines)
    let title = raw.title.trimmingCharacters(in: .whitespacesAndNewlines)
    let artist = raw.artist.trimmingCharacters(in: .whitespacesAndNewlines)
    let album = nonEmpty(raw.album)

    // Always check ads first so empty ad metadata is never dropped as an error.
    if trackId.hasPrefix(adPrefix) {
      return .success(
        makeSnapshot(
          from: raw, kind: .advertisement, trackId: trackId, title: title, artist: artist)
      )
    }

    // A bare Stopped signal carries no track metadata and must still reach the engine.
    if raw.state == .stopped && trackId.isEmpty && title.isEmpty && artist.isEmpty {
      return .success(
        TrackSnapshot(kind: .track, trackId: "", title: "", artist: "", state: .stopped)
      )
    }

    guard let kind = classifyKind(trackId) else {
      return .failure(.missingTrackId)
    }
    guard !title.isEmpty else {
      return .failure(.emptyTitle)
    }
    guard let resolvedArtist = resolveArtist(kind: kind, artist: artist, album: album) else {
      return .failure(.emptyArtist)
    }

    return .success(
      makeSnapshot(from: raw, kind: kind, trackId: trackId, title: title, artist: resolvedArtist)
    )
  }

  /// Resolves the artist field, falling back to `album` (show name) for podcast episodes.
  private static func resolveArtist(kind: TrackKind, artist: String, album: String?) -> String? {
    if !artist.isEmpty {
      return artist
    }
    if kind == .episode {
      return album
    }
    return nil
  }

  private static func makeSnapshot(
    from raw: RawFields,
    kind: TrackKind,
    trackId: String,
    title: String,
    artist: String
  ) -> TrackSnapshot {
    TrackSnapshot(
      kind: kind,
      trackId: trackId,
      title: title,
      artist: artist,
      album: nonEmpty(raw.album),
      albumArtist: nonEmpty(raw.albumArtist),
      durationSeconds: raw.durationSeconds,
      positionSeconds: raw.positionSeconds,
      state: raw.state,
      artworkUrl: nonEmpty(raw.artworkUrl),
      spotifyUrl: nonEmpty(raw.spotifyUrl),
      trackNumber: raw.trackNumber,
      discNumber: raw.discNumber
    )
  }

  /// Maps a Spotify URI prefix to its `TrackKind`, or `nil` when missing/unrecognized.
  private static func classifyKind(_ trackId: String) -> TrackKind? {
    if trackId.hasPrefix(trackPrefix) { return .track }
    if trackId.hasPrefix(episodePrefix) { return .episode }
    if trackId.hasPrefix(localPrefix) { return .local }
    return nil
  }

  /// Trims whitespace and returns `nil` for empty strings.
  static func nonEmpty(_ value: String?) -> String? {
    guard let value else { return nil }
    let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
    return trimmed.isEmpty ? nil : trimmed
  }
}
