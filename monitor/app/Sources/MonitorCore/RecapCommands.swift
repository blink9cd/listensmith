// Pure draft validation, CLI command construction, and outcome mapping for `listensmith recap`.
import Foundation
import MenubarKitCore

/// Which time window the recap covers.
public enum RecapPeriodMode: String, CaseIterable, Sendable, Equatable {
  case year
  case range
  case allTime
}

/// How top artists, albums, and tracks are ranked.
public enum RecapRankBy: String, CaseIterable, Sendable, Equatable {
  case count
  case time
}

/// Output format for the generated recap.
public enum RecapFormat: String, CaseIterable, Sendable, Equatable {
  case html
  case text
  case json

  /// File extension used for generated recap files.
  public var fileExtension: String {
    switch self {
    case .html: "html"
    case .text: "md"
    case .json: "json"
    }
  }
}

/// Editable fields in the Recap window.
public struct RecapDraft: Equatable, Sendable {
  public var periodMode: RecapPeriodMode
  public var yearText: String
  public var fromDate: String
  public var toDate: String
  public var rankBy: RecapRankBy
  public var topText: String
  public var format: RecapFormat
  public var outputPath: String
  public var storePath: String

  public init(
    periodMode: RecapPeriodMode = .year,
    yearText: String = "2026",
    fromDate: String = "",
    toDate: String = "",
    rankBy: RecapRankBy = .count,
    topText: String = "10",
    format: RecapFormat = .html,
    outputPath: String = "",
    storePath: String = ""
  ) {
    self.periodMode = periodMode
    self.yearText = yearText
    self.fromDate = fromDate
    self.toDate = toDate
    self.rankBy = rankBy
    self.topText = topText
    self.format = format
    self.outputPath = outputPath
    self.storePath = storePath
  }
}

/// Validation errors before running `listensmith recap`.
public enum RecapCommandError: Error, Equatable, Sendable {
  case invalidYear
  case invalidFromDate
  case invalidToDate
  case invertedRange
  case invalidTop
  case invalidStorePath
  case nulByte

  /// User-facing explanation of the validation error.
  public var message: String {
    switch self {
    case .invalidYear: "Enter a 4-digit calendar year (1970 or later)."
    case .invalidFromDate: "Start date must use YYYY-MM-DD."
    case .invalidToDate: "End date must use YYYY-MM-DD."
    case .invertedRange: "Start date must not be after end date."
    case .invalidTop: "Top count must be a whole number of at least 1."
    case .invalidStorePath: "Store path must be a single line."
    case .nulByte: "Fields must not contain NUL bytes."
    }
  }
}

/// Built command paired with the file path it writes.
public struct BuiltRecapCommand: Equatable, Sendable {
  public let command: Command
  public let outputPath: String

  public init(command: Command, outputPath: String) {
    self.command = command
    self.outputPath = outputPath
  }
}

/// User-facing result of running `listensmith recap`.
public enum RecapFeedback: Equatable, Sendable {
  case succeeded(outputPath: String)
  case empty
  case error(String)
}

/// Command builder and outcome parser for `listensmith recap`.
public enum RecapCommands {
  /// Subprocess timeout for generating a recap report.
  public static let timeoutSeconds: Double = 30

  /// Default output file path inside `directory` for `format`.
  public static func defaultOutputPath(format: RecapFormat, directory: String) -> String {
    let trimmed = directory.hasSuffix("/") ? String(directory.dropLast()) : directory
    return "\(trimmed)/listensmith-recap.\(format.fileExtension)"
  }

  /// Validate `draft` and build the `listensmith recap` command.
  public static func command(
    settings: MonitorSettings,
    draft: RecapDraft,
    fallbackDirectory: String
  ) -> Result<BuiltRecapCommand, RecapCommandError> {
    let rawFields = [
      draft.yearText, draft.fromDate, draft.toDate, draft.topText, draft.outputPath,
      draft.storePath,
    ]
    if rawFields.contains(where: { $0.contains("\0") }) {
      return .failure(.nulByte)
    }
    let trimmedStore = draft.storePath.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmedStore.contains(where: \.isNewline) {
      return .failure(.invalidStorePath)
    }
    let trimmedTop = draft.topText.trimmingCharacters(in: .whitespacesAndNewlines)
    guard isASCIIDigits(trimmedTop), let top = Int(trimmedTop), top >= 1 else {
      return .failure(.invalidTop)
    }
    let periodArgs: [String]
    switch periodArguments(for: draft) {
    case .failure(let error):
      return .failure(error)
    case .success(let resolved):
      periodArgs = resolved
    }
    let trimmedOut = draft.outputPath.trimmingCharacters(in: .whitespacesAndNewlines)
    let outputPath =
      trimmedOut.isEmpty
      ? defaultOutputPath(format: draft.format, directory: fallbackDirectory)
      : trimmedOut
    let storeArgs = trimmedStore.isEmpty ? [] : ["--store=\(trimmedStore)"]
    let args =
      [settings.listensmith, "recap"]
      + periodArgs
      + storeArgs
      + [
        "--format=\(draft.format.rawValue)",
        "--by=\(draft.rankBy.rawValue)",
        "--top=\(top)",
        "--out=\(outputPath)",
      ]
    let command = Command(
      executable: settings.python,
      arguments: args,
      timeoutSeconds: timeoutSeconds
    )
    return .success(BuiltRecapCommand(command: command, outputPath: outputPath))
  }

  /// Validate and format the period arguments for `draft`.
  private static func periodArguments(
    for draft: RecapDraft
  ) -> Result<[String], RecapCommandError> {
    switch draft.periodMode {
    case .year:
      let yearText = draft.yearText.trimmingCharacters(in: .whitespacesAndNewlines)
      guard yearText.count == 4, isASCIIDigits(yearText),
        let year = Int(yearText), year >= 1970, year <= 9999
      else {
        return .failure(.invalidYear)
      }
      return .success(["--year=\(year)"])
    case .range:
      return rangeArguments(fromText: draft.fromDate, toText: draft.toDate)
    case .allTime:
      return .success([])
    }
  }

  /// Validate and format `--from` / `--to` arguments.
  private static func rangeArguments(
    fromText: String, toText: String
  ) -> Result<[String], RecapCommandError> {
    let startDate = fromText.trimmingCharacters(in: .whitespacesAndNewlines)
    let endDate = toText.trimmingCharacters(in: .whitespacesAndNewlines)
    var args: [String] = []
    if !startDate.isEmpty {
      guard isValidISODate(startDate) else { return .failure(.invalidFromDate) }
      args.append("--from=\(startDate)")
    }
    if !endDate.isEmpty {
      guard isValidISODate(endDate) else { return .failure(.invalidToDate) }
      args.append("--to=\(endDate)")
    }
    if !startDate.isEmpty, !endDate.isEmpty, startDate > endDate {
      return .failure(.invertedRange)
    }
    return .success(args)
  }

  /// Map a finished `CommandOutcome` to user-facing `RecapFeedback`.
  public static func feedback(for outcome: CommandOutcome, outputPath: String) -> RecapFeedback {
    switch outcome {
    case .exited(0, _, _):
      return .succeeded(outputPath: outputPath)
    case .exited(1, _, _):
      return .empty
    case .exited(let code, _, let tail):
      let detail = tail.trimmingCharacters(in: .whitespacesAndNewlines)
      return .error(detail.isEmpty ? "Recap failed with exit code \(code)." : detail)
    case .timedOut:
      return .error("Recap timed out.")
    case .couldNotStart(let reason):
      return .error("Could not start recap: \(reason)")
    }
  }

  /// Whether `text` is non-empty and consists strictly of ASCII digits (`0`–`9`).
  private static func isASCIIDigits<S: StringProtocol>(_ text: S) -> Bool {
    !text.isEmpty && text.unicodeScalars.allSatisfy { $0.value >= 0x30 && $0.value <= 0x39 }
  }

  /// Whether `raw` is a valid calendar `YYYY-MM-DD` string.
  private static func isValidISODate(_ raw: String) -> Bool {
    let parts = raw.split(separator: "-", omittingEmptySubsequences: false)
    guard parts.count == 3, parts[0].count == 4, parts[1].count == 2, parts[2].count == 2,
      isASCIIDigits(parts[0]), isASCIIDigits(parts[1]), isASCIIDigits(parts[2]),
      let year = Int(parts[0]), let month = Int(parts[1]), let day = Int(parts[2])
    else { return false }
    var components = DateComponents()
    components.calendar = Calendar(identifier: .gregorian)
    components.year = year
    components.month = month
    components.day = day
    return components.isValidDate
  }
}
