import Foundation

/// Playback status decoded from Apple Podcasts' `widgetNowPlayingInfo` preference key.
///
/// Used as a near-instant pause signal between `MTLibrary.sqlite` database flushes.
public struct WidgetNowPlayingInfo: Equatable, Sendable {
  /// Whether Apple Podcasts reports active playback.
  public let isPlaying: Bool
  /// Optional catalog episode identifier (`adamId`), when present in the widget payload.
  public let adamId: String?
  /// Optional episode duration in seconds.
  public let duration: Double?
  /// Optional remaining playback time in seconds.
  public let timeRemaining: Double?
  /// File modification timestamp of the preferences plist in Unix epoch seconds.
  public let updatedAtUnix: Double

  public init(
    isPlaying: Bool,
    adamId: String?,
    duration: Double?,
    timeRemaining: Double?,
    updatedAtUnix: Double
  ) {
    self.isPlaying = isPlaying
    self.adamId = adamId
    self.duration = duration
    self.timeRemaining = timeRemaining
    self.updatedAtUnix = updatedAtUnix
  }

  /// Playhead position in seconds derived from `duration - timeRemaining`, clamped to
  /// `[0, duration]`, or `nil` when either field is missing, non-finite, or `duration <= 0`.
  public var positionSeconds: Double? {
    guard let duration,
      let timeRemaining,
      duration.isFinite,
      timeRemaining.isFinite,
      duration > 0
    else {
      return nil
    }
    return min(max(duration - timeRemaining, 0.0), duration)
  }
}

/// Reads the current widget now-playing snapshot from Apple Podcasts preferences.
public protocol WidgetNowPlayingReading: Sendable {
  /// Returns the decoded widget now-playing state, or `nil` if unavailable or malformed.
  func readNowPlaying() -> WidgetNowPlayingInfo?
}

/// Reads `widgetNowPlayingInfo` from Apple Podcasts' Group Container preferences plist.
///
/// All I/O and decoding failures return `nil` cleanly without throwing or degrading database
/// access status.
public struct PlistWidgetNowPlayingReader: WidgetNowPlayingReading {
  /// Relative path to the preferences plist inside the Apple Podcasts Group Container.
  public static let plistRelativePath =
    "Library/Preferences/243LU875E5.groups.com.apple.podcasts.plist"
  /// Maximum preferences plist size loaded into memory (4 MiB).
  public static let maxPlistBytes = 4 * 1024 * 1024

  private static let widgetKey = "widgetNowPlayingInfo"

  /// Full URL of the preferences plist read on each poll.
  public let plistURL: URL

  /// Creates a reader pointing directly at `plistURL`.
  public init(plistURL: URL) {
    self.plistURL = plistURL
  }

  /// Creates a reader resolving `Self.plistRelativePath` inside `containerURL`.
  public init(containerURL: URL) {
    self.plistURL = containerURL.appendingPathComponent(Self.plistRelativePath)
  }

  /// Reads and decodes `widgetNowPlayingInfo` from `plistURL`, returning `nil` on any failure.
  public func readNowPlaying() -> WidgetNowPlayingInfo? {
    guard
      let (data, modifiedAt) = BoundedFileReader.readDataWithMtime(
        at: plistURL,
        maxBytes: Self.maxPlistBytes
      ),
      let plist = try? PropertyListSerialization.propertyList(
        from: data,
        options: [],
        format: nil
      ),
      let dict = plist as? [String: Any],
      let infoData = dict[Self.widgetKey] as? Data,
      let payload = try? JSONDecoder().decode(WidgetPayload.self, from: infoData)
    else {
      return nil
    }

    return WidgetNowPlayingInfo(
      isPlaying: payload.isPlaying,
      adamId: payload.currentEpisodeID?.adamId,
      duration: payload.duration,
      timeRemaining: payload.timeRemaining,
      updatedAtUnix: modifiedAt.timeIntervalSince1970
    )
  }
}

private struct WidgetEpisodeID: Decodable {
  let adamId: String?
}

private struct WidgetPayload: Decodable {
  let isPlaying: Bool
  let currentEpisodeID: WidgetEpisodeID?
  let duration: Double?
  let timeRemaining: Double?
}
