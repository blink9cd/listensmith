import Foundation

/// Editable fields for creating or repairing `settings.json` in the Setup & Doctor window.
public struct SetupDraft: Equatable, Sendable {
  /// Default loopback relay address matching the contract's `relay_port`.
  public static let defaultRelayURL = "http://127.0.0.1:47832/"

  /// Path to the Python interpreter that runs listensmith status and admin commands.
  public var python: String
  /// Path to the `listensmith.py` dispatcher script.
  public var listensmith: String
  /// Optional path to `scrobbler.py`; blank means no scrobbler row.
  public var scrobbler: String
  /// Base HTTP(S) URL of the local relay.
  public var relayURL: String

  /// Build a draft with explicit field values.
  public init(python: String, listensmith: String, scrobbler: String, relayURL: String) {
    self.python = python
    self.listensmith = listensmith
    self.scrobbler = scrobbler
    self.relayURL = relayURL
  }

  /// Populate a draft from existing settings, or sensible defaults when unconfigured.
  public init(from settings: MonitorSettings?) {
    if let settings {
      python = settings.python
      listensmith = settings.listensmith
      scrobbler = settings.scrobbler ?? ""
      relayURL = settings.relayURL.absoluteString
    } else {
      python = ""
      listensmith = ""
      scrobbler = ""
      relayURL = Self.defaultRelayURL
    }
  }
}

/// Severity of one preflight check in the Doctor checklist.
public enum DoctorCheckStatus: Equatable, Sendable {
  /// Check passed with no issues.
  case pass
  /// Configuration is usable, but a capability will be limited.
  case warning
  /// Configuration is invalid and must be fixed before saving.
  case fail
}

/// One row of the in-app Doctor preflight checklist.
public struct DoctorCheckItem: Equatable, Sendable, Identifiable {
  /// Stable identifier for SwiftUI diffing and tests.
  public let id: String
  /// Human-readable check name.
  public let title: String
  /// Result severity.
  public let status: DoctorCheckStatus
  /// Actionable detail explaining the result.
  public let detail: String

  /// Create a check row.
  public init(id: String, title: String, status: DoctorCheckStatus, detail: String) {
    self.id = id
    self.title = title
    self.status = status
    self.detail = detail
  }
}

/// Validation failure produced before writing `settings.json`.
public enum SetupValidationError: Error, Equatable, Sendable, CustomStringConvertible {
  /// A required or optional path is empty or not absolute.
  case relativePath(String)
  /// A path does not point to an existing regular file.
  case missingFile(String)
  /// `relay_url` is not a valid http or https URL with a host.
  case badRelayURL
  /// The destination `settings.json` path is a symbolic link.
  case settingsIsSymlink

  /// User-facing explanation of the validation error.
  public var description: String {
    switch self {
    case .relativePath(let field): "\(field) must be an absolute path"
    case .missingFile(let field): "\(field) does not point to an existing file"
    case .badRelayURL: "relay_url must be an http or https address with a host"
    case .settingsIsSymlink: "settings.json path is a symbolic link and cannot be overwritten"
    }
  }
}

/// Outcome of validating and saving `settings.json` from the Setup & Doctor form.
public enum SetupSaveOutcome: Equatable, Sendable {
  /// Settings passed validation, were written atomically, and are ready to apply.
  case saved(MonitorSettings)
  /// Validation or atomic write failed with a user-facing message.
  case failed(String)
}

/// Pure preflight doctor checks, validation, and atomic persistence for `MonitorSettings`.
public enum SetupDoctor {
  /// Run all preflight checks on `draft` against `settingsPath` using `prober`.
  @MainActor
  public static func preflightChecks(
    draft: SetupDraft, settingsPath: String, prober: any FileProber
  ) -> [DoctorCheckItem] {
    [
      checkRequiredFile(
        id: "python", title: "Python interpreter", raw: draft.python, prober: prober),
      checkRequiredFile(
        id: "listensmith", title: "Listensmith dispatcher", raw: draft.listensmith, prober: prober),
      checkOptionalFile(
        id: "scrobbler", title: "Scrobbler script", raw: draft.scrobbler, prober: prober),
      checkRelayURL(raw: draft.relayURL),
      checkSettingsTarget(settingsPath: settingsPath, prober: prober),
    ]
  }

  /// Validate `draft` and return a `MonitorSettings` ready to encode and save.
  @MainActor
  public static func validate(
    draft: SetupDraft, settingsPath: String, prober: any FileProber
  ) -> Result<MonitorSettings, SetupValidationError> {
    if prober.isSymlink(atPath: settingsPath) {
      return .failure(.settingsIsSymlink)
    }
    let python = trimmed(draft.python)
    guard python.hasPrefix("/") else { return .failure(.relativePath("python")) }
    guard prober.isFile(atPath: python) else { return .failure(.missingFile("python")) }

    let listensmith = trimmed(draft.listensmith)
    guard listensmith.hasPrefix("/") else { return .failure(.relativePath("listensmith")) }
    guard prober.isFile(atPath: listensmith) else { return .failure(.missingFile("listensmith")) }

    let rawScrobbler = trimmed(draft.scrobbler)
    let scrobbler: String?
    if rawScrobbler.isEmpty {
      scrobbler = nil
    } else {
      guard rawScrobbler.hasPrefix("/") else { return .failure(.relativePath("scrobbler")) }
      guard prober.isFile(atPath: rawScrobbler) else { return .failure(.missingFile("scrobbler")) }
      scrobbler = rawScrobbler
    }

    guard let relay = parsedRelayURL(trimmed(draft.relayURL)) else {
      return .failure(.badRelayURL)
    }
    return .success(
      MonitorSettings(
        format: MonitorSettings.supportedFormat,
        python: python,
        listensmith: listensmith,
        scrobbler: scrobbler,
        relayURL: relay))
  }

  /// Validate `draft`, encode `settings.json`, and atomically write it through `writer`.
  @MainActor
  public static func save(
    draft: SetupDraft, settingsPath: String, prober: any FileProber, writer: any SettingsWriter
  ) -> SetupSaveOutcome {
    switch validate(draft: draft, settingsPath: settingsPath, prober: prober) {
    case .failure(let error):
      return .failed(error.description)
    case .success(let settings):
      let encoded = try? settings.encode()
      let data = encoded ?? Data()  // coverage: ignore: validated settings always encode as JSON
      switch writer.writeSettings(data) {
      case .success:
        return .saved(settings)
      case .failure(let writeError):
        return .failed("Could not write settings: \(writeError.description)")
      }
    }
  }

  /// Trim leading and trailing whitespace/newlines.
  private static func trimmed(_ text: String) -> String {
    text.trimmingCharacters(in: .whitespacesAndNewlines)
  }

  /// Parse an http or https URL with a non-empty host, normalizing a trailing slash.
  private static func parsedRelayURL(_ text: String) -> URL? {
    guard let components = URLComponents(string: text),
      let scheme = components.scheme, ["http", "https"].contains(scheme),
      let host = components.host, !host.isEmpty
    else { return nil }
    let normalized = text.hasSuffix("/") ? text : text + "/"
    return URL(string: normalized)
  }

  /// Preflight check for a required absolute file path.
  @MainActor
  private static func checkRequiredFile(
    id: String, title: String, raw: String, prober: any FileProber
  ) -> DoctorCheckItem {
    let path = trimmed(raw)
    if !path.hasPrefix("/") {
      return DoctorCheckItem(
        id: id, title: title, status: .fail, detail: "Enter an absolute path starting with /")
    }
    if !prober.isFile(atPath: path) {
      return DoctorCheckItem(
        id: id, title: title, status: .fail, detail: "File not found at \(path)")
    }
    return DoctorCheckItem(id: id, title: title, status: .pass, detail: "Found at \(path)")
  }

  /// Preflight check for an optional absolute file path.
  @MainActor
  private static func checkOptionalFile(
    id: String, title: String, raw: String, prober: any FileProber
  ) -> DoctorCheckItem {
    let path = trimmed(raw)
    if path.isEmpty {
      return DoctorCheckItem(
        id: id, title: title, status: .pass, detail: "Optional (no Scrobbler row will be shown)")
    }
    return checkRequiredFile(id: id, title: title, raw: path, prober: prober)
  }

  /// Preflight check for the relay base URL.
  private static func checkRelayURL(raw: String) -> DoctorCheckItem {
    let text = trimmed(raw)
    guard let url = parsedRelayURL(text) else {
      return DoctorCheckItem(
        id: "relay", title: "Relay address", status: .fail,
        detail: "Must be an http:// or https:// address with a host")
    }
    if url.port == nil {
      return DoctorCheckItem(
        id: "relay", title: "Relay address", status: .warning,
        detail: "Reachable, but lyrics timing nudges require an explicit port")
    }
    return DoctorCheckItem(
      id: "relay", title: "Relay address", status: .pass, detail: url.absoluteString)
  }

  /// Preflight check for the settings file path itself.
  @MainActor
  private static func checkSettingsTarget(
    settingsPath: String, prober: any FileProber
  ) -> DoctorCheckItem {
    if prober.isSymlink(atPath: settingsPath) {
      return DoctorCheckItem(
        id: "settings", title: "Settings file", status: .fail,
        detail: "Refused: \(settingsPath) is a symbolic link")
    }
    return DoctorCheckItem(
      id: "settings", title: "Settings file", status: .pass,
      detail: "Ready to write atomically to \(settingsPath)")
  }
}
