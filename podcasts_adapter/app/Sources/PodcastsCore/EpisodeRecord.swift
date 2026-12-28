import Foundation

/// A single played or in-progress episode row read from Apple Podcasts' `MTLibrary.sqlite`.
///
/// Timestamps are converted from Core Data epoch (`2001-01-01T00:00:00Z`) to Unix epoch seconds.
public struct EpisodeRow: Equatable, Sendable {
  /// Seconds between the Unix epoch (`1970-01-01`) and the Core Data epoch (`2001-01-01`).
  public static let coreDataEpochOffset: Double = 978_307_200.0

  public let uuid: String
  public let storeTrackId: Int64?
  public let guid: String?
  public let episodeTitle: String
  public let showTitle: String
  public let author: String?
  public let durationSeconds: Double?
  public let playheadSeconds: Double
  public let playState: Int
  public let playCount: Int
  public let manuallySet: Bool
  public let lastDatePlayedUnix: Double
  public let episodeArtworkTemplate: String?
  public let podcastImageUrl: String?
  public let episodeDescriptionPlain: String?
  public let episodeDescriptionHTML: String?
  public let showDescription: String?
  public let transcriptIdentifier: String?
  public let playbackRate: Double?

  public init(
    uuid: String,
    storeTrackId: Int64? = nil,
    guid: String? = nil,
    episodeTitle: String,
    showTitle: String,
    author: String? = nil,
    durationSeconds: Double? = nil,
    playheadSeconds: Double,
    playState: Int,
    playCount: Int,
    manuallySet: Bool,
    lastDatePlayedUnix: Double,
    episodeArtworkTemplate: String? = nil,
    podcastImageUrl: String? = nil,
    episodeDescriptionPlain: String? = nil,
    episodeDescriptionHTML: String? = nil,
    showDescription: String? = nil,
    transcriptIdentifier: String? = nil,
    playbackRate: Double? = nil
  ) {
    self.uuid = uuid
    self.storeTrackId = storeTrackId
    self.guid = guid
    self.episodeTitle = episodeTitle
    self.showTitle = showTitle
    self.author = author
    self.durationSeconds = durationSeconds
    self.playheadSeconds = playheadSeconds
    self.playState = playState
    self.playCount = playCount
    self.manuallySet = manuallySet
    self.lastDatePlayedUnix = lastDatePlayedUnix
    self.episodeArtworkTemplate = episodeArtworkTemplate
    self.podcastImageUrl = podcastImageUrl
    self.episodeDescriptionPlain = episodeDescriptionPlain
    self.episodeDescriptionHTML = episodeDescriptionHTML
    self.showDescription = showDescription
    self.transcriptIdentifier = transcriptIdentifier
    self.playbackRate = playbackRate
  }
}

/// Episodes read from `MTLibrary.sqlite` together with a count of malformed/incomplete rows skipped.
public struct EpisodeReadResult: Equatable, Sendable {
  public let episodes: [EpisodeRow]
  public let skippedRows: Int

  public init(episodes: [EpisodeRow], skippedRows: Int) {
    self.episodes = episodes
    self.skippedRows = skippedRows
  }
}
