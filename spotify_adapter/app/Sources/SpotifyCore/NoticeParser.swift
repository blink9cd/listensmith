import Foundation

/// Parses `com.spotify.client.PlaybackStateChanged` notification `userInfo` dictionaries
/// into normalized `TrackSnapshot` values.
public enum NoticeParser {
  private static let millisecondsPerSecond = 1_000.0

  /// Parses Spotify's `PlaybackStateChanged` `userInfo` dictionary.
  ///
  /// Key spellings are pinned verbatim to Spotify desktop's live distributed notification payload.
  public static func parse(_ userInfo: [AnyHashable: Any])
    -> Result<TrackSnapshot, DroppedNoticeReason>
  {
    guard let rawState = userInfo[AnyHashable("Player State")] as? String,
      !rawState.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    else {
      return .failure(.missingPlayerState)
    }
    guard let state = PlayerState.parse(rawState) else {
      return .failure(.unknownPlayerState)
    }

    let durationMs = nonNegativeDouble(userInfo[AnyHashable("Duration")])
    let durationSeconds = durationMs.map { $0 / millisecondsPerSecond }
    let positionSeconds = nonNegativeDouble(userInfo[AnyHashable("Playback Position")])

    let fields = SnapshotValidator.RawFields(
      state: state,
      trackId: (userInfo[AnyHashable("Track ID")] as? String) ?? "",
      title: (userInfo[AnyHashable("Name")] as? String) ?? "",
      artist: (userInfo[AnyHashable("Artist")] as? String) ?? "",
      album: userInfo[AnyHashable("Album")] as? String,
      albumArtist: userInfo[AnyHashable("Album Artist")] as? String,
      durationSeconds: durationSeconds,
      positionSeconds: positionSeconds,
      artworkUrl: nil,
      spotifyUrl: nil,
      trackNumber: positiveInt(userInfo[AnyHashable("Track Number")]),
      discNumber: positiveInt(userInfo[AnyHashable("Disc Number")])
    )
    return SnapshotValidator.validate(fields)
  }

  /// Extracts a finite non-negative `Double`, rejecting booleans and negative numbers.
  private static func nonNegativeDouble(_ value: Any?) -> Double? {
    if value is Bool { return nil }
    let number: Double
    if let doubleValue = value as? Double {
      number = doubleValue
    } else if let intValue = value as? Int {
      number = Double(intValue)
    } else if let floatValue = value as? Float {
      number = Double(floatValue)
    } else {
      #if !canImport(Darwin)
        if let nsNumber = value as? NSNumber {
          number = nsNumber.doubleValue
        } else {
          return nil
        }
      #else
        return nil
      #endif
    }
    guard number.isFinite, number >= 0 else { return nil }
    return number
  }

  /// Extracts a positive `Int`, rejecting booleans and non-positive values.
  private static func positiveInt(_ value: Any?) -> Int? {
    if value is Bool { return nil }
    let number: Int
    if let intValue = value as? Int {
      number = intValue
    } else {
      #if !canImport(Darwin)
        if let nsNumber = value as? NSNumber {
          number = nsNumber.intValue
        } else {
          return nil
        }
      #else
        return nil
      #endif
    }
    return number > 0 ? number : nil
  }
}
