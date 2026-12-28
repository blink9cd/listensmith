import Foundation

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Errors thrown by `WatermarkStore` when persisting or reading `state/watermark.json`.
public enum WatermarkStoreError: Error, Equatable, Sendable {
  /// A POSIX file operation failed with `errno`.
  case posixError(call: String, code: Int32)
}

/// Last observed playback position, play count, and active play-piece state for one episode.
public struct EpisodeWatermark: Codable, Equatable, Sendable {
  public var playCount: Int
  public var playheadSeconds: Double
  public var lastDatePlayedUnix: Double
  public var playId: String?
  public var nextPiece: Int

  public init(
    playCount: Int,
    playheadSeconds: Double,
    lastDatePlayedUnix: Double,
    playId: String? = nil,
    nextPiece: Int = 1
  ) {
    self.playCount = playCount
    self.playheadSeconds = playheadSeconds
    self.lastDatePlayedUnix = lastDatePlayedUnix
    self.playId = playId
    self.nextPiece = nextPiece
  }

  private enum CodingKeys: String, CodingKey {
    case playCount = "play_count"
    case playheadSeconds = "playhead_seconds"
    case lastDatePlayedUnix = "last_date_played_unix"
    case playId = "play_id"
    case nextPiece = "next_piece"
  }
}

/// Persisted baseline and per-episode playback watermark state keyed by episode `ZUUID`.
public struct WatermarkState: Codable, Equatable, Sendable {
  public static let currentVersion = 1

  public var version: Int
  public var episodes: [String: EpisodeWatermark]

  public init(version: Int = currentVersion, episodes: [String: EpisodeWatermark] = [:]) {
    self.version = version
    self.episodes = episodes
  }
}

/// Atomically loads and saves `state/watermark.json` via temp-file, `fsync`, and `rename`.
public struct WatermarkStore: Sendable {
  /// Maximum number of bytes read from `watermark.json` (16 MiB).
  public static let maxWatermarkBytes = 16 * 1024 * 1024
  private static let tempPrefix = ".watermark-tmp-"

  /// Destination path for `watermark.json`.
  public let watermarkFile: URL

  public init(watermarkFile: URL) {
    self.watermarkFile = watermarkFile
  }

  /// Loads `WatermarkState` from `watermarkFile` without following symlinks, or returns `nil`
  /// when the file does not exist.
  public func load() throws -> WatermarkState? {
    let data: Data
    do {
      data = try AtomicWrite.readBounded(
        from: watermarkFile,
        maxBytes: Self.maxWatermarkBytes,
        makeError: WatermarkStoreError.posixError,
        tooLargeError: WatermarkStoreError.posixError(call: "read", code: EFBIG)
      )
    } catch WatermarkStoreError.posixError(call: "open", code: ENOENT) {
      return nil
    }
    return try JSONDecoder().decode(WatermarkState.self, from: data)
  }

  /// Encodes `state` as sorted JSON and replaces `watermarkFile` atomically.
  public func save(_ state: WatermarkState) throws {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    let data = try encoder.encode(state)
    try AtomicWrite.write(
      data,
      to: watermarkFile,
      tempPrefix: Self.tempPrefix,
      makeError: WatermarkStoreError.posixError
    )
  }
}
