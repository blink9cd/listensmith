import Foundation
import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome

/// One validated override ruling to send to `linernotes override`.
public enum LinernotesOverrideAction: Equatable, Sendable {
  /// Set an artist's MusicBrainz ID.
  case artistMBID(artist: String, mbid: String)
  /// Mark an artist as having no MusicBrainz match.
  case artistNoMatch(artist: String)
  /// Supply a UTF-8 summary file for an artist.
  case artistSummaryFile(artist: String, filePath: String)
  /// Supply a local photo file (and optional credit) for an artist.
  case artistPhoto(artist: String, filePath: String, credit: String?)
  /// Set an album's release-group MusicBrainz ID.
  case albumMBID(artist: String, album: String, mbid: String)
  /// Mark an album as having no MusicBrainz match.
  case albumNoMatch(artist: String, album: String)
  /// Supply a UTF-8 summary file for an album.
  case albumSummaryFile(artist: String, album: String, filePath: String)
  /// Set a song's recording MusicBrainz ID.
  case songMBID(artist: String, title: String, album: String?, mbid: String)
  /// Mark a song as having no MusicBrainz match.
  case songNoMatch(artist: String, title: String, album: String?)
  /// Supply a UTF-8 summary file for a song.
  case songSummaryFile(artist: String, title: String, album: String?, filePath: String)
  /// Supply a local cover image for a cover key.
  case coverImage(coverKey: String, filePath: String)
}

/// Validation failure before running `linernotes override`.
public enum LinernotesOverrideError: Error, Equatable, Sendable, CustomStringConvertible {
  /// A required text field was empty or whitespace.
  case blankField(String)
  /// A text field contained an embedded NUL byte.
  case containsNUL(String)
  /// The supplied MBID is not a valid UUID.
  case invalidMBID
  /// The supplied cover key does not match `catalog-<digits>` or `album-<16 hex>`.
  case invalidCoverKey
  /// The supplied file path is not absolute.
  case relativeFilePath

  /// User-facing explanation of the refusal.
  public var description: String {
    switch self {
    case .blankField(let name): "\(name) cannot be blank"
    case .containsNUL(let name): "\(name) cannot contain a NUL character"
    case .invalidMBID: "MBID must be a valid UUID"
    case .invalidCoverKey: "Cover key must be catalog-<digits> or album-<16 hex digits>"
    case .relativeFilePath: "File path must be an absolute path"
    }
  }
}

/// Command builders for `linernotes review --json` and `linernotes override`.
public enum LinernotesOverrideCommands {
  /// Timeout for interactive review and override CLI calls.
  public static let timeoutSeconds: Double = 20

  /// Validate `action` and build the `linernotes override` command.
  public static func command(
    settings: MonitorSettings, action: LinernotesOverrideAction
  ) -> Result<Command, LinernotesOverrideError> {
    switch overrideArguments(for: action) {
    case .failure(let error):
      return .failure(error)
    case .success(let tail):
      let args = [settings.listensmith, "linernotes", "override"] + tail
      return .success(
        Command(executable: settings.python, arguments: args, timeoutSeconds: timeoutSeconds))
    }
  }

  /// Build validated CLI arguments after `linernotes override`.
  private static func overrideArguments(
    for action: LinernotesOverrideAction
  ) -> Result<[String], LinernotesOverrideError> {
    switch action {
    case .coverImage(let coverKey, let filePath):
      guard let cleanKey = validatedCoverKey(coverKey) else { return .failure(.invalidCoverKey) }
      return validatedFileArgs("--image", filePath).map { ["--cover-key=\(cleanKey)"] + $0 }
    case .artistMBID, .artistNoMatch, .artistSummaryFile, .artistPhoto:
      return artistArguments(for: action)
    case .albumMBID, .albumNoMatch, .albumSummaryFile, .songMBID, .songNoMatch, .songSummaryFile:
      return noteArguments(for: action)
    }
  }

  /// Build validated CLI arguments for artist override actions.
  private static func artistArguments(
    for action: LinernotesOverrideAction
  ) -> Result<[String], LinernotesOverrideError> {
    switch action {
    case .artistMBID(let artist, let mbid):
      return namedTarget(artist: artist).flatMap { base in
        validatedMBIDArgs(mbid).map { base + $0 }
      }
    case .artistNoMatch(let artist):
      return namedTarget(artist: artist).map { $0 + ["--no-match"] }
    case .artistSummaryFile(let artist, let filePath):
      return namedTarget(artist: artist).flatMap { base in
        validatedFileArgs("--summary-file", filePath).map { base + $0 }
      }
    case .artistPhoto(let artist, let filePath, let credit):
      return namedTarget(artist: artist).flatMap { base in
        validatedFileArgs("--photo", filePath).flatMap { photoArgs in
          validatedOptionalText(credit, field: "photo_credit").map { cleanCredit in
            let creditArgs = cleanCredit.map { ["--photo-credit=\($0)"] } ?? []
            return base + photoArgs + creditArgs
          }
        }
      }
    default:  // coverage: ignore: dispatched only for artist cases
      return .failure(.blankField("artist"))
    }
  }

  /// Build validated CLI arguments for album and song override actions.
  private static func noteArguments(
    for action: LinernotesOverrideAction
  ) -> Result<[String], LinernotesOverrideError> {
    switch action {
    case .albumMBID(let artist, let album, let mbid):
      return namedTarget(artist: artist, album: album).flatMap { base in
        validatedMBIDArgs(mbid).map { base + $0 }
      }
    case .albumNoMatch(let artist, let album):
      return namedTarget(artist: artist, album: album).map { $0 + ["--no-match"] }
    case .albumSummaryFile(let artist, let album, let filePath):
      return namedTarget(artist: artist, album: album).flatMap { base in
        validatedFileArgs("--summary-file", filePath).map { base + $0 }
      }
    case .songMBID(let artist, let title, let album, let mbid):
      return namedTarget(artist: artist, title: title, optionalAlbum: album).flatMap { base in
        validatedMBIDArgs(mbid).map { base + $0 }
      }
    case .songNoMatch(let artist, let title, let album):
      return namedTarget(artist: artist, title: title, optionalAlbum: album).map {
        $0 + ["--no-match"]
      }
    case .songSummaryFile(let artist, let title, let album, let filePath):
      return namedTarget(artist: artist, title: title, optionalAlbum: album).flatMap { base in
        validatedFileArgs("--summary-file", filePath).map { base + $0 }
      }
    default:  // coverage: ignore: dispatched only for album/song cases
      return .failure(.blankField("artist"))
    }
  }

  /// Validate and format `--artist=...` plus optional `--album=...` / `--title=...` flags.
  private static func namedTarget(
    artist: String, album: String? = nil, title: String? = nil, optionalAlbum: String? = nil
  ) -> Result<[String], LinernotesOverrideError> {
    var args: [String] = []
    if let err = appendRequired(artist, flag: "--artist", field: "artist", to: &args) {
      return .failure(err)
    }
    if let album, let err = appendRequired(album, flag: "--album", field: "album", to: &args) {
      return .failure(err)
    }
    if let title, let err = appendRequired(title, flag: "--title", field: "title", to: &args) {
      return .failure(err)
    }
    if let optionalAlbum {
      switch validatedOptionalText(optionalAlbum, field: "album") {
      case .failure(let error): return .failure(error)
      case .success(let cleanOptAlbum):
        if let cleanOptAlbum { args.append("--album=\(cleanOptAlbum)") }
      }
    }
    return .success(args)
  }

  /// Validate a required text field and append `<flag>=<value>` to `args`.
  private static func appendRequired(
    _ text: String, flag: String, field: String, to args: inout [String]
  ) -> LinernotesOverrideError? {
    switch validatedRequiredText(text, field: field) {
    case .failure(let error):
      return error
    case .success(let clean):
      args.append("\(flag)=\(clean)")
      return nil
    }
  }

  /// Validate a required text field: non-blank and free of NUL bytes.
  private static func validatedRequiredText(
    _ text: String, field: String
  ) -> Result<String, LinernotesOverrideError> {
    if text.contains("\0") { return .failure(.containsNUL(field)) }
    guard let clean = nonBlank(text) else { return .failure(.blankField(field)) }
    return .success(clean)
  }

  /// Validate an optional text field: nil if blank, or free of NUL bytes.
  private static func validatedOptionalText(
    _ text: String?, field: String
  ) -> Result<String?, LinernotesOverrideError> {
    guard let text else { return .success(nil) }
    if text.contains("\0") { return .failure(.containsNUL(field)) }
    return .success(nonBlank(text))
  }

  /// Validate an MBID and format `["--mbid=<uuid>"]`.
  private static func validatedMBIDArgs(
    _ mbid: String
  ) -> Result<[String], LinernotesOverrideError> {
    guard let clean = normalizedUUID(mbid) else { return .failure(.invalidMBID) }
    return .success(["--mbid=\(clean)"])
  }

  /// Validate an absolute file path free of NUL bytes and format `["<flag>=<path>"]`.
  private static func validatedFileArgs(
    _ flag: String, _ filePath: String
  ) -> Result<[String], LinernotesOverrideError> {
    if filePath.contains("\0") { return .failure(.containsNUL("file path")) }
    guard let clean = absolutePath(filePath) else { return .failure(.relativeFilePath) }
    return .success(["\(flag)=\(clean)"])
  }

  /// Return trimmed text if non-empty.
  private static func nonBlank(_ text: String) -> String? {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    return trimmed.isEmpty ? nil : trimmed
  }

  /// Return trimmed path if it starts with `/`.
  private static func absolutePath(_ text: String) -> String? {
    guard let trimmed = nonBlank(text), trimmed.hasPrefix("/") else { return nil }
    return trimmed
  }

  /// Validate a UUID string and normalize it to lowercase.
  static func normalizedUUID(_ text: String) -> String? {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    guard trimmed.count == 36, UUID(uuidString: trimmed) != nil else { return nil }
    return trimmed
  }

  /// Validate `catalog-<digits>` or `album-<16 lowercase hex>`.
  private static func validatedCoverKey(_ text: String) -> String? {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.hasPrefix("catalog-") {
      let digits = trimmed.dropFirst("catalog-".count)
      guard !digits.isEmpty, digits.allSatisfy({ $0.isASCII && $0.isNumber }) else { return nil }
      return trimmed
    }
    if trimmed.hasPrefix("album-") {
      let hex = trimmed.dropFirst("album-".count)
      guard hex.count == 16, hex.allSatisfy({ "0123456789abcdef".contains($0) }) else {
        return nil
      }
      return trimmed
    }
    return nil
  }
}

/// User-facing outcome of an interactive CLI command.
public enum CommandFeedback: Equatable, Sendable {
  /// The command succeeded with this message.
  case succeeded(String)
  /// The command failed with this error message.
  case error(String)
}

/// Translates CLI command outcomes into user-facing success or error text.
public enum LinernotesCommandParser {
  /// Extract a concise success message or error text from `outcome`.
  public static func message(for outcome: CommandOutcome) -> CommandFeedback {
    switch outcome {
    case .exited(0, let output, _):
      let text = (String(bytes: output, encoding: .utf8) ?? "")
        .trimmingCharacters(in: .whitespacesAndNewlines)
      return .succeeded(text.isEmpty ? "Saved" : text)
    case .exited(let code, _, let errorTail):
      let trimmed = errorTail.trimmingCharacters(in: .whitespacesAndNewlines)
      return .error(trimmed.isEmpty ? "Command failed (exit \(code))" : trimmed)
    case .timedOut:
      return .error("Command timed out")
    case .couldNotStart(let reason):
      return .error("Could not start: \(reason)")
    }
  }
}
