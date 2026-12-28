import Foundation

/// Live playback state emitted in `playing_now` updates.
public enum PlaybackState: String, Codable, Equatable, Sendable {
  case playing
  case paused
  case buffering
  case stopped
}

/// A finished or flushed podcast listening segment ready to be queued as a `single` listen.
public struct ClosedPlay: Equatable, Sendable {
  public let episode: EpisodeRow
  public let playId: String
  public let piece: Int
  public let listenedAt: Int
  public let durationPlayedMs: Int
  /// `true` for live Mac ticks; `false` for synced iOS/iPad or catch-up jumps.
  public let isLive: Bool

  public init(
    episode: EpisodeRow,
    playId: String,
    piece: Int,
    listenedAt: Int,
    durationPlayedMs: Int,
    isLive: Bool
  ) {
    self.episode = episode
    self.playId = playId
    self.piece = piece
    self.listenedAt = listenedAt
    self.durationPlayedMs = durationPlayedMs
    self.isLive = isLive
  }
}

/// A live Mac podcast playback snapshot ready to be sent to `relay` as `playing_now`.
public struct NowPlayingEvent: Equatable, Sendable {
  public let episode: EpisodeRow
  public let playId: String
  public let state: PlaybackState
  public let positionSeconds: Double
  public let measuredAt: Double

  public init(
    episode: EpisodeRow,
    playId: String,
    state: PlaybackState,
    positionSeconds: Double,
    measuredAt: Double
  ) {
    self.episode = episode
    self.playId = playId
    self.state = state
    self.positionSeconds = positionSeconds
    self.measuredAt = measuredAt
  }
}

/// Builds ListenBrainz/Listensmith contract JSON dictionaries for podcast `single` listens
/// and live `playing_now` updates.
public enum RecordBuilder {
  /// Contract `submission_client` identifier for this adapter.
  public static let submissionClient = "podcasts_adapter"
  /// Contract `media_player` name.
  public static let mediaPlayer = "Podcasts"
  /// Contract `ls_catalog_provider` value for Apple Podcasts catalog items.
  public static let catalogProvider = "apple_podcasts"

  private static let artworkToken = "{w}x{h}bb.{f}"
  private static let artworkReplacement = "1200x1200bb.jpg"
  private static let minUnixSeconds = 1_033_430_400
  private static let maxUnixSeconds = 253_402_300_799
  private static let maxDurationSeconds = 2_073_600
  private static let maxDurationMs = 2_073_600_000
  private static let minPiece = 1
  private static let maxPiece = 999
  private static let minArtworkUrlLength = 10
  private static let maxArtworkUrlLength = 2_048
  private static let defaultPlaybackRate = 1.0
  private static let maxPlaybackRate = 16.0

  /// Builds a Listensmith `single` listen payload dictionary for a flushed podcast segment.
  ///
  /// Device fields (`ls_device` and `ls_device_type`) are attached only when `play.isLive` is
  /// `true` so synced iPhone/iPad plays are never misattributed to the Mac.
  public static func single(
    _ play: ClosedPlay,
    version: String,
    device: String? = nil,
    deviceType: String? = nil
  ) -> [String: Any] {
    var info = commonAdditionalInfo(
      for: play.episode,
      version: version,
      device: play.isLive ? device : nil,
      deviceType: play.isLive ? deviceType : nil
    )
    info["ls_play_id"] = play.playId.lowercased()
    info["ls_piece"] = clampedInt(play.piece, min: minPiece, max: maxPiece)
    info["duration_played_ms"] = clampedInt(play.durationPlayedMs, min: 0, max: maxDurationMs)

    let listenedAt = clampedInt(play.listenedAt, min: minUnixSeconds, max: maxUnixSeconds)
    let metadata = trackMetadata(for: play.episode, additionalInfo: info)
    let item: [String: Any] = [
      "listened_at": listenedAt,
      "track_metadata": metadata,
    ]
    return [
      "listen_type": "single",
      "payload": [item],
    ]
  }

  /// Builds a Listensmith `playing_now` payload dictionary for a live Mac playback update.
  public static func playingNow(
    _ event: NowPlayingEvent,
    version: String,
    device: String? = nil,
    deviceType: String? = nil
  ) -> [String: Any] {
    var info = commonAdditionalInfo(
      for: event.episode,
      version: version,
      device: device,
      deviceType: deviceType
    )
    info["ls_play_id"] = event.playId.lowercased()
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
    if let rate = event.episode.playbackRate,
      rate.isFinite,
      rate > 0,
      rate <= maxPlaybackRate,
      rate != defaultPlaybackRate
    {
      info["ls_rate"] = rate
    }

    let metadata = trackMetadata(for: event.episode, additionalInfo: info)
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

  /// Resolves `ls_artwork_url` by expanding `{w}x{h}bb.{f}` in `episodeArtworkTemplate` to
  /// `1200x1200bb.jpg`, falling back to `podcastImageUrl` only when valid `https://`.
  public static func resolvedArtworkURL(
    episodeTemplate: String?,
    podcastImageUrl: String?
  ) -> String? {
    if let template = trimmedNonEmpty(episodeTemplate) {
      let expanded = template.replacingOccurrences(of: artworkToken, with: artworkReplacement)
      if let valid = validArtworkURL(expanded) {
        return valid
      }
    }
    return validArtworkURL(podcastImageUrl)
  }

  private static func trackMetadata(
    for episode: EpisodeRow,
    additionalInfo: [String: Any]
  ) -> [String: Any] {
    var metadata: [String: Any] = [
      "artist_name": episode.showTitle,
      "track_name": episode.episodeTitle,
      "additional_info": additionalInfo,
    ]
    let showTrimmed = episode.showTitle.trimmingCharacters(in: .whitespacesAndNewlines)
    if let author = trimmedNonEmpty(episode.author), author != showTrimmed {
      metadata["release_name"] = author
    }
    return metadata
  }

  private static func commonAdditionalInfo(
    for episode: EpisodeRow,
    version: String,
    device: String?,
    deviceType: String?
  ) -> [String: Any] {
    var info: [String: Any] = [
      "submission_client": submissionClient,
      "submission_client_version": version,
      "media_player": mediaPlayer,
      "ls_media_type": "podcast",
    ]

    if let duration = episode.durationSeconds, duration.isFinite, duration > 0 {
      let roundedMs = (duration * 1000.0).rounded()
      if roundedMs >= 1 && roundedMs <= Double(maxDurationMs) {
        info["duration_ms"] = Int(roundedMs)
      }
    }

    if let storeTrackId = episode.storeTrackId, storeTrackId > 0 {
      info["ls_source"] = "catalog"
      info["ls_catalog_provider"] = catalogProvider
      info["ls_catalog_id"] = String(storeTrackId)
    }

    if let artworkURL = resolvedArtworkURL(
      episodeTemplate: episode.episodeArtworkTemplate,
      podcastImageUrl: episode.podcastImageUrl
    ) {
      info["ls_artwork_url"] = artworkURL
    }

    if let validDevice = AdapterConfig.sanitizedDevice(device) {
      info["ls_device"] = validDevice
    }
    if let validDeviceType = AdapterConfig.sanitizedDeviceType(deviceType) {
      info["ls_device_type"] = validDeviceType
    }

    return info
  }

  private static func trimmedNonEmpty(_ raw: String?) -> String? {
    guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty
    else {
      return nil
    }
    return trimmed
  }

  private static func validArtworkURL(_ raw: String?) -> String? {
    guard let url = trimmedNonEmpty(raw),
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
}
