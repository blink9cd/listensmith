import Foundation

/// Builds ListenBrainz/Listensmith contract JSON dictionaries for `single` listens
/// and `playing_now` live updates.
public enum RecordBuilder {
  /// Contract `submission_client` identifier for this adapter.
  public static let submissionClient = "listensmith-spotify"
  /// Contract `media_player` name.
  public static let mediaPlayer = "Spotify"
  /// Contract `music_service` domain.
  public static let musicService = "spotify.com"
  /// Contract `music_service_name` display name.
  public static let musicServiceName = "Spotify"
  /// Contract `ls_catalog_provider` value for Spotify catalog items.
  public static let catalogProvider = "spotify"

  private static let minUnixSeconds = 1_033_430_400
  private static let maxUnixSeconds = 253_402_300_799
  private static let maxDurationSeconds = 2_073_600
  private static let minPiece = 1
  private static let maxPiece = 999
  private static let maxDiscNumber = 999
  private static let minArtworkUrlLength = 10
  private static let maxArtworkUrlLength = 2_048
  private static let openSpotifyBase = "https://open.spotify.com/"

  /// Builds a Listensmith `single` listen payload dictionary for a finished play piece.
  public static func single(
    _ play: ClosedPlay,
    version: String,
    device: String? = nil,
    deviceType: String? = nil
  ) -> [String: Any] {
    var info = commonAdditionalInfo(
      for: play.snapshot,
      version: version,
      device: device,
      deviceType: deviceType
    )
    info["ls_play_id"] = play.playId.lowercased()
    info["ls_piece"] = clampedInt(play.piece, min: minPiece, max: maxPiece)
    info["duration_played"] = clampedWholeSeconds(
      play.heardSeconds,
      min: 0,
      max: maxDurationSeconds
    )

    let listenedAt = clampedWholeSeconds(
      play.startedAt,
      min: minUnixSeconds,
      max: maxUnixSeconds
    )
    let metadata = trackMetadata(for: play.snapshot, additionalInfo: info)
    let item: [String: Any] = [
      "listened_at": listenedAt,
      "track_metadata": metadata,
    ]
    return [
      "listen_type": "single",
      "payload": [item],
    ]
  }

  /// Builds a Listensmith `playing_now` payload dictionary for a live playback update.
  public static func playingNow(
    _ event: NowPlayingEvent,
    version: String,
    device: String? = nil,
    deviceType: String? = nil
  ) -> [String: Any] {
    var info = commonAdditionalInfo(
      for: event.snapshot,
      version: version,
      device: device,
      deviceType: deviceType
    )
    if let playId = SnapshotValidator.nonEmpty(event.playId) {
      info["ls_play_id"] = playId.lowercased()
    }
    info["ls_state"] = event.state.rawValue
    info["ls_position_seconds"] = clampedDouble(
      event.positionSeconds,
      min: 0.0,
      max: Double(maxDurationSeconds)
    )
    info["ls_measured_at"] = clampedDouble(
      event.measuredAt,
      min: Double(minUnixSeconds),
      max: Double(maxUnixSeconds)
    )

    let metadata = trackMetadata(for: event.snapshot, additionalInfo: info)
    let item: [String: Any] = [
      "track_metadata": metadata
    ]
    return [
      "listen_type": "playing_now",
      "payload": [item],
    ]
  }

  /// Serializes a built record dictionary into deterministic UTF-8 JSON bytes.
  public static func jsonData(_ record: [String: Any]) throws -> Data {
    try JSONSerialization.data(withJSONObject: record, options: [.sortedKeys])
  }

  private static func trackMetadata(
    for snapshot: TrackSnapshot,
    additionalInfo: [String: Any]
  ) -> [String: Any] {
    var metadata: [String: Any] = [
      "artist_name": snapshot.artist,
      "track_name": snapshot.title,
      "additional_info": additionalInfo,
    ]
    if let album = SnapshotValidator.nonEmpty(snapshot.album) {
      metadata["release_name"] = album
    }
    return metadata
  }

  private static func commonAdditionalInfo(
    for snapshot: TrackSnapshot,
    version: String,
    device: String?,
    deviceType: String?
  ) -> [String: Any] {
    var info: [String: Any] = [
      "submission_client": submissionClient,
      "submission_client_version": version,
      "media_player": mediaPlayer,
      "music_service": musicService,
      "music_service_name": musicServiceName,
    ]

    addCatalogFields(for: snapshot, to: &info)
    addOptionalTrackFields(for: snapshot, to: &info)
    if let validDevice = AdapterConfig.sanitizedDevice(device) {
      info["ls_device"] = validDevice
    }
    if let validDeviceType = AdapterConfig.sanitizedDeviceType(deviceType) {
      info["ls_device_type"] = validDeviceType
    }
    return info
  }

  private static func addCatalogFields(
    for snapshot: TrackSnapshot,
    to info: inout [String: Any]
  ) {
    switch snapshot.kind {
    case .track:
      info["ls_media_type"] = "music"
      info["ls_source"] = "catalog"
      info["ls_catalog_provider"] = catalogProvider
      info["ls_catalog_id"] = snapshot.trackId
      if let webUrl = canonicalWebUrl(
        for: snapshot, prefix: SnapshotValidator.trackPrefix, path: "track")
      {
        info["spotify_id"] = webUrl
        info["origin_url"] = webUrl
      }
    case .episode:
      info["ls_media_type"] = "podcast"
      info["ls_source"] = "catalog"
      info["ls_catalog_provider"] = catalogProvider
      info["ls_catalog_id"] = snapshot.trackId
      if let webUrl = canonicalWebUrl(
        for: snapshot, prefix: SnapshotValidator.episodePrefix, path: "episode")
      {
        info["origin_url"] = webUrl
      }
    case .local:
      info["ls_media_type"] = "music"
    case .advertisement:
      info["ls_media_type"] = "other"
    }
  }

  private static func addOptionalTrackFields(
    for snapshot: TrackSnapshot,
    to info: inout [String: Any]
  ) {
    if let duration = snapshot.durationSeconds, duration.isFinite, duration > 0 {
      let rounded = duration.rounded()
      if rounded >= 1 && rounded <= Double(maxDurationSeconds) {
        info["duration"] = Int(rounded)
      }
    }
    if let trackNumber = snapshot.trackNumber, trackNumber > 0 {
      info["tracknumber"] = String(trackNumber)
    }
    if let discNumber = snapshot.discNumber, discNumber >= 1 && discNumber <= maxDiscNumber {
      info["ls_disc_number"] = discNumber
    }
    if let albumArtist = SnapshotValidator.nonEmpty(snapshot.albumArtist),
      albumArtist != snapshot.artist
    {
      info["ls_album_artist"] = albumArtist
    }
    if let artworkUrl = validArtworkUrl(snapshot.artworkUrl) {
      info["ls_artwork_url"] = artworkUrl
    }
  }

  /// Derives the `https://open.spotify.com/...` URL from `spotifyUrl` or `trackId`.
  private static func canonicalWebUrl(
    for snapshot: TrackSnapshot,
    prefix: String,
    path: String
  ) -> String? {
    if let explicit = SnapshotValidator.nonEmpty(snapshot.spotifyUrl),
      explicit.hasPrefix(openSpotifyBase)
    {
      return explicit
    }
    guard snapshot.trackId.hasPrefix(prefix) else { return nil }
    let identifier = String(snapshot.trackId.dropFirst(prefix.count))
    guard !identifier.isEmpty else { return nil }
    return "\(openSpotifyBase)\(path)/\(identifier)"
  }

  /// Validates `ls_artwork_url` against the contract's HTTPS, length, and no-whitespace rules.
  private static func validArtworkUrl(_ raw: String?) -> String? {
    guard let url = SnapshotValidator.nonEmpty(raw),
      url.hasPrefix("https://"),
      url.count >= minArtworkUrlLength,
      url.count <= maxArtworkUrlLength,
      !url.contains(where: \.isWhitespace)
    else {
      return nil
    }
    return url
  }

  private static func clampedInt(_ value: Int, min lower: Int, max upper: Int) -> Int {
    Swift.min(Swift.max(value, lower), upper)
  }

  private static func clampedDouble(
    _ value: Double,
    min lower: Double,
    max upper: Double
  ) -> Double {
    guard value.isFinite else { return lower }
    return Swift.min(Swift.max(value, lower), upper)
  }

  private static func clampedWholeSeconds(_ value: Double, min lower: Int, max upper: Int) -> Int {
    guard value.isFinite else { return lower }
    let floored = value.rounded(.down)
    if floored < Double(lower) { return lower }
    if floored > Double(upper) { return upper }
    return Int(floored)
  }
}
