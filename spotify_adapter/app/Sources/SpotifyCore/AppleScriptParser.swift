import Foundation

/// Parses single-round-trip field-delimited AppleScript replies from Spotify desktop
/// into normalized `TrackSnapshot` values.
public enum AppleScriptParser {
  /// ASCII unit separator delimiting fields in the AppleScript response.
  public static let fieldSeparator = "\u{1F}"
  /// Expected number of unit-separated fields in one AppleScript response.
  public static let expectedFieldCount = 12

  private static let millisecondsPerSecond = 1_000.0
  private static let missingValueToken = "missing value"

  /// Parses a unit-separated AppleScript reply in fixed field order:
  /// `state, position, id, name, artist, album, albumArtist, durationMs,
  /// trackNumber, discNumber, artworkUrl, spotifyUrl`.
  public static func parse(_ raw: String) -> Result<TrackSnapshot, DroppedNoticeReason> {
    let trimmedLine = stripTrailingNewlines(raw)
    let fields = trimmedLine.split(
      separator: Character(fieldSeparator),
      omittingEmptySubsequences: false
    ).map(String.init)

    guard fields.count == expectedFieldCount else {
      return .failure(.malformedPayload)
    }

    guard let rawState = cleanField(fields[0]) else {
      return .failure(.missingPlayerState)
    }
    guard let state = PlayerState.parse(rawState) else {
      return .failure(.unknownPlayerState)
    }

    let positionSeconds = parseNonNegativeDouble(fields[1])
    let durationSeconds = parseNonNegativeDouble(fields[7]).map { $0 / millisecondsPerSecond }

    let rawFields = SnapshotValidator.RawFields(
      state: state,
      trackId: cleanField(fields[2]) ?? "",
      title: cleanField(fields[3]) ?? "",
      artist: cleanField(fields[4]) ?? "",
      album: cleanField(fields[5]),
      albumArtist: cleanField(fields[6]),
      durationSeconds: durationSeconds,
      positionSeconds: positionSeconds,
      artworkUrl: cleanField(fields[10]),
      spotifyUrl: cleanField(fields[11]),
      trackNumber: parsePositiveInt(fields[8]),
      discNumber: parsePositiveInt(fields[9])
    )
    return SnapshotValidator.validate(rawFields)
  }

  /// Strips only trailing line endings so trailing empty unit-separated fields stay intact.
  private static func stripTrailingNewlines(_ text: String) -> String {
    var end = text.endIndex
    while end > text.startIndex {
      let prev = text.index(before: end)
      let char = text[prev]
      if char.isNewline {
        end = prev
      } else {
        break
      }
    }
    return String(text[..<end])
  }

  /// Returns `nil` for empty strings and AppleScript's `missing value` placeholder.
  private static func cleanField(_ field: String) -> String? {
    let trimmed = field.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.isEmpty || trimmed.lowercased() == missingValueToken {
      return nil
    }
    return trimmed
  }

  private static func parseNonNegativeDouble(_ field: String) -> Double? {
    guard let cleaned = cleanField(field),
      let value = Double(cleaned),
      value.isFinite,
      value >= 0
    else {
      return nil
    }
    return value
  }

  private static func parsePositiveInt(_ field: String) -> Int? {
    guard let cleaned = cleanField(field), let value = Int(cleaned), value > 0 else {
      return nil
    }
    return value
  }
}
