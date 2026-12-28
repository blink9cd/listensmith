import Foundation
import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome

/// Record kind filter for `linernotes list --kind`.
public enum LinernotesBrowseKind: String, CaseIterable, Identifiable, Sendable {
  case all, artists, albums, songs

  /// Stable identifier for SwiftUI pickers.
  public var id: String { rawValue }

  /// Human-readable picker label.
  public var displayName: String {
    switch self {
    case .all: "All"
    case .artists: "Artists"
    case .albums: "Albums"
    case .songs: "Songs"
    }
  }
}

/// Effective state filter for `linernotes list --state`.
public enum LinernotesBrowseState: String, CaseIterable, Identifiable, Sendable {
  case all, sure, review
  case noMatch = "no_match"
  case failed, pending

  /// Stable identifier for SwiftUI pickers.
  public var id: String { rawValue }

  /// Human-readable picker label.
  public var displayName: String {
    switch self {
    case .all: "All"
    case .sure: "Sure"
    case .review: "Review"
    case .noMatch: "No Match"
    case .failed: "Failed"
    case .pending: "Pending"
    }
  }
}

/// Validation or decoding failure for liner notes fetch, bulk, and browse actions.
public enum LinernotesActionError: Error, Equatable, Sendable, CustomStringConvertible {
  /// A required text field was empty or whitespace.
  case blankField(String)
  /// A text field contained an embedded NUL byte.
  case containsNUL(String)
  /// The supplied MBID is not a valid UUID.
  case invalidMBID
  /// The CLI output was not valid JSON for the expected schema.
  case malformed
  /// The JSON payload declared an unsupported format version.
  case unsupportedFormat(Int)

  /// User-facing explanation of the error.
  public var description: String {
    switch self {
    case .blankField(let name): "\(name) cannot be blank"
    case .containsNUL(let name): "\(name) cannot contain a NUL character"
    case .invalidMBID: "MBID must be a valid UUID"
    case .malformed: "Could not decode liner notes JSON output"
    case .unsupportedFormat(let version): "Unsupported liner notes JSON format (\(version))"
    }
  }
}

/// One artist entry from `linernotes list --json`.
public struct LinernotesListArtist: Codable, Equatable, Sendable, Identifiable {
  /// Display artist name.
  public let artist: String
  /// Effective state (`sure`, `review`, `no_match`, `failed`, `pending`).
  public let state: String
  /// Effective MusicBrainz artist UUID, if any.
  public let mbid: String?
  /// Whether a summary is held or overridden.
  public let hasSummary: Bool
  /// Whether a photo file is present on disk.
  public let hasPhoto: Bool
  /// Whether an override entry exists.
  public let overridden: Bool

  /// Stable identifier for SwiftUI lists.
  public var id: String { "artist:\(artist)" }

  enum CodingKeys: String, CodingKey {
    case artist, state, mbid, overridden
    case hasSummary = "has_summary"
    case hasPhoto = "has_photo"
  }
}

/// One album entry from `linernotes list --json`.
public struct LinernotesListAlbum: Codable, Equatable, Sendable, Identifiable {
  /// Artist name.
  public let artist: String
  /// Album title.
  public let album: String
  /// Effective state.
  public let state: String
  /// Effective MusicBrainz release-group UUID, if any.
  public let mbid: String?
  /// Whether a summary is held or overridden.
  public let hasSummary: Bool
  /// Whether an override entry exists.
  public let overridden: Bool

  /// Stable identifier for SwiftUI lists.
  public var id: String { "album:\(artist)\u{1F}\(album)" }

  enum CodingKeys: String, CodingKey {
    case artist, album, state, mbid, overridden
    case hasSummary = "has_summary"
  }
}

/// One song entry from `linernotes list --json`.
public struct LinernotesListSong: Codable, Equatable, Sendable, Identifiable {
  /// Artist name.
  public let artist: String
  /// Song title.
  public let title: String
  /// Optional album title.
  public let album: String?
  /// Effective state.
  public let state: String
  /// Effective MusicBrainz recording UUID, if any.
  public let mbid: String?
  /// Whether a summary is held or overridden.
  public let hasSummary: Bool
  /// Whether an override entry exists.
  public let overridden: Bool

  /// Stable identifier for SwiftUI lists.
  public var id: String { "song:\(artist)\u{1F}\(title)\u{1F}\(album ?? "")" }

  enum CodingKeys: String, CodingKey {
    case artist, title, album, state, mbid, overridden
    case hasSummary = "has_summary"
  }
}

/// Structured output of `linernotes list --json`.
public struct LinernotesListSnapshot: Codable, Equatable, Sendable {
  /// Supported payload format version.
  public static let supportedFormat = 1

  /// Payload format version.
  public let format: Int
  /// Matching artist entries.
  public let artists: [LinernotesListArtist]
  /// Matching album entries.
  public let albums: [LinernotesListAlbum]
  /// Matching song entries.
  public let songs: [LinernotesListSong]

  /// Whether no entries matched in any category.
  public var isEmpty: Bool {
    artists.isEmpty && albums.isEmpty && songs.isEmpty
  }

  /// Total number of matching entries across all kinds.
  public var totalCount: Int {
    artists.count + albums.count + songs.count
  }

  /// Decode and validate a `linernotes list --json` payload.
  public static func decode(
    _ data: Data
  ) throws(LinernotesActionError) -> LinernotesListSnapshot {
    guard let decoded = try? JSONDecoder().decode(LinernotesListSnapshot.self, from: data) else {
      throw .malformed
    }
    guard decoded.format == supportedFormat else {
      throw .unsupportedFormat(decoded.format)
    }
    return decoded
  }
}

/// Attribution metadata for a cached or overridden artist photo.
public struct LinernotesShowCredit: Codable, Equatable, Sendable {
  /// License short name or `"non-free"` / `"unknown"`.
  public let license: String
  /// Attribution author text.
  public let author: String
  /// Source file description URL.
  public let sourceURL: String
  /// Whether the image is non-free.
  public let nonfree: Bool

  enum CodingKeys: String, CodingKey {
    case license, author, nonfree
    case sourceURL = "source_url"
  }
}

/// Structured output of `linernotes show --json` for an artist, album, or song.
public struct LinernotesShowSnapshot: Codable, Equatable, Sendable {
  /// Supported payload format version.
  public static let supportedFormat = 1

  public let format: Int
  public let kind: String
  public let artist: String
  public let album: String?
  public let title: String?
  public let state: String
  public let mbid: String?
  public let year: Int?
  public let summary: String?
  public let pageURL: String?
  public let photo: String?
  public let credit: LinernotesShowCredit?
  public let tracks: [String]?
  public let writers: [String]?
  public let producers: [String]?
  public let featuring: [String]?

  /// Validated `http`/`https` URL with a non-empty host for `pageURL`, or `nil` when absent or unsafe.
  public var safePageURL: URL? {
    guard let raw = pageURL, let url = URL(string: raw),
      let scheme = url.scheme?.lowercased(),
      ["http", "https"].contains(scheme),
      let host = url.host, !host.isEmpty
    else { return nil }
    return url
  }

  enum CodingKeys: String, CodingKey {
    case format, kind, artist, album, title, state, mbid, year, summary, photo, credit
    case tracks, writers, producers, featuring
    case pageURL = "page_url"
  }

  /// Decode and validate a `linernotes show --json` payload.
  public static func decode(
    _ data: Data
  ) throws(LinernotesActionError) -> LinernotesShowSnapshot {
    guard let decoded = try? JSONDecoder().decode(LinernotesShowSnapshot.self, from: data) else {
      throw .malformed
    }
    guard decoded.format == supportedFormat else {
      throw .unsupportedFormat(decoded.format)
    }
    return decoded
  }
}

/// Command builders and outcome formatters for `linernotes` bulk, watch, fetch, list, and show.
public enum LinernotesActionCommands {
  /// Timeout for bulk library downloads (1 hour).
  public static let bulkTimeoutSeconds: Double = 3600
  /// Timeout for a single store catch-up pass (30 minutes).
  public static let watchOnceTimeoutSeconds: Double = 1800
  /// Timeout for fetching a single artist (2 minutes).
  public static let fetchTimeoutSeconds: Double = 120
  /// Timeout for read-only cache listing and inspection.
  public static let browseTimeoutSeconds: Double = 20

  /// Build `linernotes bulk [--albums=DIR] [--retry-failed]`.
  public static func bulkCommand(
    settings: MonitorSettings, albums: String?, retryFailed: Bool
  ) -> Command {
    var args = [settings.listensmith, "linernotes", "bulk"]
    if let albums {
      let trimmed = albums.trimmingCharacters(in: .whitespacesAndNewlines)
      if !trimmed.isEmpty { args.append("--albums=\(trimmed)") }
    }
    if retryFailed { args.append("--retry-failed") }
    return Command(executable: settings.python, arguments: args, timeoutSeconds: bulkTimeoutSeconds)
  }

  /// Build `linernotes watch --once`.
  public static func watchOnceCommand(settings: MonitorSettings) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.listensmith, "linernotes", "watch", "--once"],
      timeoutSeconds: watchOnceTimeoutSeconds)
  }

  /// Validate inputs and build `linernotes fetch --artist=NAME [--album=TITLE ...] [--mbid=UUID]`.
  public static func fetchCommand(
    settings: MonitorSettings, artist: String, albums: [String], mbid: String?
  ) -> Result<Command, LinernotesActionError> {
    if artist.contains("\0") { return .failure(.containsNUL("artist")) }
    let cleanArtist = artist.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !cleanArtist.isEmpty else { return .failure(.blankField("artist")) }

    var args = [settings.listensmith, "linernotes", "fetch", "--artist=\(cleanArtist)"]
    for rawAlbum in albums {
      if rawAlbum.contains("\0") { return .failure(.containsNUL("album")) }
      let cleanAlbum = rawAlbum.trimmingCharacters(in: .whitespacesAndNewlines)
      if !cleanAlbum.isEmpty { args.append("--album=\(cleanAlbum)") }
    }
    if let mbid {
      let trimmed = mbid.trimmingCharacters(in: .whitespacesAndNewlines)
      if !trimmed.isEmpty {
        guard let cleanMBID = LinernotesOverrideCommands.normalizedUUID(trimmed) else {
          return .failure(.invalidMBID)
        }
        args.append("--mbid=\(cleanMBID)")
      }
    }
    return .success(
      Command(executable: settings.python, arguments: args, timeoutSeconds: fetchTimeoutSeconds))
  }

  /// Build `linernotes list --kind=<kind> --state=<state> [--query=TEXT] [--limit=N] --json`.
  public static func listCommand(
    settings: MonitorSettings,
    kind: LinernotesBrowseKind,
    state: LinernotesBrowseState,
    query: String,
    limit: Int
  ) -> Command {
    var args = [
      settings.listensmith, "linernotes", "list",
      "--kind=\(kind.rawValue)",
      "--state=\(state.rawValue)",
    ]
    let cleanQuery = query.trimmingCharacters(in: .whitespacesAndNewlines)
    if !cleanQuery.isEmpty { args.append("--query=\(cleanQuery)") }
    if limit > 0 { args.append("--limit=\(limit)") }
    args.append("--json")
    return Command(
      executable: settings.python, arguments: args, timeoutSeconds: browseTimeoutSeconds)
  }

  /// Build `linernotes show --artist=NAME [--album=TITLE] [--title=SONG] --json`.
  public static func showCommand(
    settings: MonitorSettings, artist: String, album: String?, title: String?
  ) -> Command {
    let cleanArtist = artist.trimmingCharacters(in: .whitespacesAndNewlines)
    var args = [settings.listensmith, "linernotes", "show", "--artist=\(cleanArtist)"]
    if let album {
      let cleanAlbum = album.trimmingCharacters(in: .whitespacesAndNewlines)
      if !cleanAlbum.isEmpty { args.append("--album=\(cleanAlbum)") }
    }
    if let title {
      let cleanTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
      if !cleanTitle.isEmpty { args.append("--title=\(cleanTitle)") }
    }
    args.append("--json")
    return Command(
      executable: settings.python, arguments: args, timeoutSeconds: browseTimeoutSeconds)
  }

  /// Format a concise `(message, isError)` status banner from a command `outcome`.
  public static func outcomeMessage(label: String, outcome: CommandOutcome) -> (String, Bool) {
    switch outcome {
    case .exited(0, let output, _):
      let text = (String(bytes: output, encoding: .utf8) ?? "")
        .trimmingCharacters(in: .whitespacesAndNewlines)
      if let lastLine = text.split(whereSeparator: \.isNewline).last {
        return ("\(label): \(lastLine)", false)
      }
      return ("\(label) completed.", false)
    case .exited(let code, _, let errorTail):
      let trimmed = errorTail.trimmingCharacters(in: .whitespacesAndNewlines)
      let detail = trimmed.isEmpty ? " (exit \(code))" : ": \(trimmed)"
      return ("\(label) failed\(detail)", true)
    case .timedOut:
      return ("\(label) timed out.", true)
    case .couldNotStart(let reason):
      return ("\(label) could not start: \(reason)", true)
    }
  }

  /// Format full stdout/stderr text for the output log box.
  public static func formatOutputLog(outcome: CommandOutcome) -> String {
    switch outcome {
    case .exited(let code, let output, let errorTail):
      let stdout = (String(bytes: output, encoding: .utf8) ?? "")
        .trimmingCharacters(in: .whitespacesAndNewlines)
      let stderr = errorTail.trimmingCharacters(in: .whitespacesAndNewlines)
      switch (stdout.isEmpty, stderr.isEmpty) {
      case (false, false): return "\(stdout)\n\nstderr:\n\(stderr)"
      case (false, true): return stdout
      case (true, false): return "stderr:\n\(stderr)"
      case (true, true): return "(exit \(code), no output)"
      }
    case .timedOut:
      return "Command timed out."
    case .couldNotStart(let reason):
      return "Could not start: \(reason)"
    }
  }
}
