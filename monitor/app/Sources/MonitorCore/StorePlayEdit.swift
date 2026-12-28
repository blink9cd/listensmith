import Foundation
import struct MenubarKitCore.Command

/// A JSON value inside a correction's `amend` payload, formatted for display.
public enum AmendDisplayValue: Codable, Equatable, Sendable {
  /// A JSON string.
  case string(String)
  /// A JSON boolean.
  case bool(Bool)
  /// A JSON integer.
  case int(Int)
  /// A JSON floating-point number.
  case double(Double)
  /// A JSON null (field removal).
  case null
  /// A nested JSON object (such as `additional_info`).
  case object([String: AmendDisplayValue])
  /// A JSON array.
  case array([AmendDisplayValue])

  /// Decode any JSON value.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.singleValueContainer()
    if container.decodeNil() {
      self = .null
    } else if let value = try? container.decode(Bool.self) {
      self = .bool(value)
    } else if let value = try? container.decode(Int.self) {
      self = .int(value)
    } else if let value = try? container.decode(Double.self) {
      self = .double(value)
    } else if let value = try? container.decode(String.self) {
      self = .string(value)
    } else if let value = try? container.decode([String: AmendDisplayValue].self) {
      self = .object(value)
    } else {
      self = .array(try container.decode([AmendDisplayValue].self))
    }
  }

  /// Compact display string for the Corrections tab.
  public var displayText: String {
    switch self {
    case .string(let text): "\"\(text)\""
    case .bool(let flag): flag ? "true" : "false"
    case .int(let number): String(number)
    case .double(let number): String(number)
    case .null: "null"
    case .object(let map):
      "{" + map.keys.sorted().map { "\($0): \(map[$0]!.displayText)" }.joined(separator: ", ") + "}"
    case .array(let items):
      "[" + items.map(\.displayText).joined(separator: ", ") + "]"
    }
  }
}

/// One correction record returned by `store correct --list --json`.
public struct StoreCorrection: Codable, Equatable, Sendable, Identifiable {
  /// Correction UUID.
  public let id: String
  /// Client that submitted the play.
  public let submissionClient: String
  /// Play UUID.
  public let playID: String
  /// `"ignore"` or `"amend"`.
  public let kind: String
  /// Amended fields, or nil for ignore corrections.
  public let amend: [String: AmendDisplayValue]?
  /// Epoch timestamp when created.
  public let madeAt: Int
  /// Epoch timestamp when undone, or nil while active.
  public let undoneAt: Int?

  /// Whether this correction is currently active.
  public var isActive: Bool { undoneAt == nil }

  /// One-line summary of the amended fields, or nil when `amend` is absent.
  public var amendSummary: String? {
    guard let amend, !amend.isEmpty else { return nil }
    return amend.keys.sorted().map { "\($0): \(amend[$0]!.displayText)" }.joined(separator: ", ")
  }

  enum CodingKeys: String, CodingKey {
    case id, kind, amend
    case submissionClient = "submission_client"
    case playID = "play_id"
    case madeAt = "made_at"
    case undoneAt = "undone_at"
  }
}

/// One recent play returned by `store correct --recent --json`.
public struct StorePlay: Codable, Equatable, Sendable, Identifiable {
  /// Client that submitted the play.
  public let submissionClient: String
  /// Play UUID.
  public let playID: String
  /// Epoch timestamp of the latest piece.
  public let listenedAt: Int
  /// Effective artist name (with active amend applied).
  public let artistName: String
  /// Effective track name (with active amend applied).
  public let trackName: String
  /// Effective release/album name, if present.
  public let releaseName: String?
  /// Number of stored pieces for this play.
  public let pieceCount: Int
  /// Active correction on this play, if any.
  public let activeCorrection: StoreCorrection?

  /// Stable identifier for SwiftUI lists.
  public var id: String { "\(submissionClient):\(playID)" }

  enum CodingKeys: String, CodingKey {
    case submissionClient = "submission_client"
    case playID = "play_id"
    case listenedAt = "listened_at"
    case artistName = "artist_name"
    case trackName = "track_name"
    case releaseName = "release_name"
    case pieceCount = "piece_count"
    case activeCorrection = "active_correction"
  }
}

/// Validation or decoding error for store play editing.
public enum StorePlayEditError: Error, Equatable, Sendable, CustomStringConvertible {
  /// Output from `store correct` was not valid JSON.
  case malformedResponse
  /// Output declared an unsupported format version.
  case unsupportedFormat(Int)
  /// Submission client was empty.
  case blankClient
  /// A text field contained an embedded NUL byte.
  case containsNUL(String)
  /// Play ID was not a valid UUID.
  case invalidPlayID
  /// Correction ID was not a valid UUID.
  case invalidCorrectionID
  /// Amend specified no fields to change.
  case emptyAmend
  /// `additional_info` text was not a JSON object.
  case invalidAdditionalInfo
  /// `additional_info` contained a forbidden identity or duration key.
  case forbiddenAdditionalInfoKey(String)

  /// User-facing explanation of the error.
  public var description: String {
    switch self {
    case .malformedResponse: "Could not read store response"
    case .unsupportedFormat(let format): "Unsupported store response format \(format)"
    case .blankClient: "Submission client cannot be blank"
    case .containsNUL(let field): "\(field) cannot contain a NUL character"
    case .invalidPlayID: "Play ID must be a valid UUID"
    case .invalidCorrectionID: "Correction ID must be a valid UUID"
    case .emptyAmend: "Enter at least one field to amend"
    case .invalidAdditionalInfo: "Additional info must be a valid JSON object"
    case .forbiddenAdditionalInfoKey(let key):
      "additional_info/\(key) cannot be amended"
    }
  }
}

/// Decoded payload of `store correct --recent --json`.
public struct StorePlaysSnapshot: Codable, Equatable, Sendable {
  /// Supported payload format version.
  public static let supportedFormat = 1

  /// Payload format version.
  public let format: Int
  /// Recent plays, newest first.
  public let plays: [StorePlay]

  /// Decode and validate a recent-plays snapshot.
  public static func decode(_ data: Data) throws(StorePlayEditError) -> StorePlaysSnapshot {
    guard let decoded = try? JSONDecoder().decode(StorePlaysSnapshot.self, from: data) else {
      throw .malformedResponse
    }
    guard decoded.format == supportedFormat else {
      throw .unsupportedFormat(decoded.format)
    }
    return decoded
  }
}

/// Decoded payload of `store correct --list --json`.
public struct StoreCorrectionsSnapshot: Codable, Equatable, Sendable {
  /// Supported payload format version.
  public static let supportedFormat = 1

  /// Payload format version.
  public let format: Int
  /// All corrections, oldest first.
  public let corrections: [StoreCorrection]

  /// Decode and validate a corrections snapshot.
  public static func decode(_ data: Data) throws(StorePlayEditError) -> StoreCorrectionsSnapshot {
    guard let decoded = try? JSONDecoder().decode(StoreCorrectionsSnapshot.self, from: data) else {
      throw .malformedResponse
    }
    guard decoded.format == supportedFormat else {
      throw .unsupportedFormat(decoded.format)
    }
    return decoded
  }
}

/// Editable fields for amending a play's track metadata.
public struct StoreAmendDraft: Equatable, Sendable {
  /// New artist name; blank leaves unchanged.
  public var artistName: String
  /// New track name; blank leaves unchanged.
  public var trackName: String
  /// New release/album name; blank leaves unchanged unless `clearReleaseName` is true.
  public var releaseName: String
  /// When true, sets `release_name` to JSON `null` to remove it.
  public var clearReleaseName: Bool
  /// Optional JSON object merged into `additional_info`.
  public var additionalInfoJSON: String

  /// Build an amend draft.
  public init(
    artistName: String, trackName: String, releaseName: String, clearReleaseName: Bool,
    additionalInfoJSON: String
  ) {
    self.artistName = artistName
    self.trackName = trackName
    self.releaseName = releaseName
    self.clearReleaseName = clearReleaseName
    self.additionalInfoJSON = additionalInfoJSON
  }
}

/// Pure validation and CLI command builders for `store correct`.
public enum StorePlayEditCommands {
  /// Timeout for interactive store edit commands.
  public static let timeoutSeconds: Double = 20

  /// Keys inside `additional_info` that `store_correct` forbids amending.
  public static let forbiddenInfoKeys: Set<String> = [
    "submission_client", "submission_client_version", "ls_play_id", "ls_piece",
    "duration", "duration_ms", "duration_played", "duration_played_ms",
  ]

  /// Command listing recent plays as JSON.
  public static func recentPlaysCommand(
    settings: MonitorSettings, limit: Int = 50
  ) -> Command {
    let bounded = max(limit, 1)
    return Command(
      executable: settings.python,
      arguments: [
        settings.listensmith, "store", "correct", "--recent", "--limit=\(bounded)", "--json",
      ],
      timeoutSeconds: timeoutSeconds)
  }

  /// Command listing all corrections as JSON.
  public static func listCorrectionsCommand(settings: MonitorSettings) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.listensmith, "store", "correct", "--list", "--json"],
      timeoutSeconds: timeoutSeconds)
  }

  /// Validate and build `store correct --ignore`.
  public static func ignoreCommand(
    settings: MonitorSettings, client: String, playID: String
  ) -> Result<Command, StorePlayEditError> {
    if client.contains("\0") { return .failure(.containsNUL("client")) }
    let cleanClient = client.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !cleanClient.isEmpty else { return .failure(.blankClient) }
    guard let cleanPlayID = LinernotesOverrideCommands.normalizedUUID(playID) else {
      return .failure(.invalidPlayID)
    }
    return .success(
      Command(
        executable: settings.python,
        arguments: [
          settings.listensmith, "store", "correct",
          "--client=\(cleanClient)", "--play-id=\(cleanPlayID)", "--ignore",
        ],
        timeoutSeconds: timeoutSeconds))
  }

  /// Validate and build `store correct --amend-json`.
  public static func amendCommand(
    settings: MonitorSettings, client: String, playID: String, draft: StoreAmendDraft
  ) -> Result<Command, StorePlayEditError> {
    if client.contains("\0") { return .failure(.containsNUL("client")) }
    let cleanClient = client.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !cleanClient.isEmpty else { return .failure(.blankClient) }
    guard let cleanPlayID = LinernotesOverrideCommands.normalizedUUID(playID) else {
      return .failure(.invalidPlayID)
    }
    if let badField = firstNULField(in: draft) { return .failure(.containsNUL(badField)) }
    let payload: [String: Any]
    switch amendPayload(for: draft) {
    case .failure(let error): return .failure(error)
    case .success(let built): payload = built
    }
    let encoded = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys])
    let jsonData = encoded ?? Data("{}".utf8)  // coverage: ignore: JSON always encodes
    let jsonString =
      String(bytes: jsonData, encoding: .utf8) ?? "{}"  // coverage: ignore: JSON is UTF-8
    return .success(
      Command(
        executable: settings.python,
        arguments: [
          settings.listensmith, "store", "correct",
          "--client=\(cleanClient)", "--play-id=\(cleanPlayID)", "--amend-json=\(jsonString)",
        ],
        timeoutSeconds: timeoutSeconds))
  }

  /// First field in `draft` containing an embedded NUL byte, or nil.
  private static func firstNULField(in draft: StoreAmendDraft) -> String? {
    let fields = [
      ("artist_name", draft.artistName),
      ("track_name", draft.trackName),
      ("release_name", draft.releaseName),
      ("additional_info", draft.additionalInfoJSON),
    ]
    return fields.first { $0.1.contains("\0") }?.0
  }

  /// Build and validate the JSON dictionary for `draft`.
  private static func amendPayload(
    for draft: StoreAmendDraft
  ) -> Result<[String: Any], StorePlayEditError> {
    var payload: [String: Any] = [:]
    let artist = draft.artistName.trimmingCharacters(in: .whitespacesAndNewlines)
    if !artist.isEmpty { payload["artist_name"] = artist }
    let track = draft.trackName.trimmingCharacters(in: .whitespacesAndNewlines)
    if !track.isEmpty { payload["track_name"] = track }
    if draft.clearReleaseName {
      payload["release_name"] = NSNull()
    } else {
      let release = draft.releaseName.trimmingCharacters(in: .whitespacesAndNewlines)
      if !release.isEmpty { payload["release_name"] = release }
    }
    let infoText = draft.additionalInfoJSON.trimmingCharacters(in: .whitespacesAndNewlines)
    if !infoText.isEmpty {
      guard let data = infoText.data(using: .utf8),
        let parsed = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
      else {
        return .failure(.invalidAdditionalInfo)
      }
      if let bad = parsed.keys.sorted().first(where: { forbiddenInfoKeys.contains($0) }) {
        return .failure(.forbiddenAdditionalInfoKey(bad))
      }
      payload["additional_info"] = parsed
    }
    guard !payload.isEmpty else { return .failure(.emptyAmend) }
    return .success(payload)
  }

  /// Validate and build `store correct --undo`.
  public static func undoCommand(
    settings: MonitorSettings, correctionID: String
  ) -> Result<Command, StorePlayEditError> {
    guard let cleanID = LinernotesOverrideCommands.normalizedUUID(correctionID) else {
      return .failure(.invalidCorrectionID)
    }
    return .success(
      Command(
        executable: settings.python,
        arguments: [settings.listensmith, "store", "correct", "--undo=\(cleanID)"],
        timeoutSeconds: timeoutSeconds))
  }
}
