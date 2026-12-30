// Pure CLI command builders and outcome formatting for installing and uninstalling
// Listensmith services from the Monitor Setup & Doctor window.
import Foundation
import MenubarKitCore

/// Pure command builders and outcome formatters for Listensmith services.
public enum ServiceCommands {
  /// Default subprocess timeout for install/uninstall commands.
  public static let defaultTimeoutSeconds: Double = 60.0
  /// Generous timeout for `monitor install`, which builds and signs the app bundle.
  public static let monitorInstallTimeoutSeconds: Double = 300.0

  /// Validate `draft` and build `listensmith store install`.
  public static func storeInstall(
    settings: MonitorSettings, draft: StoreServiceDraft
  ) -> Result<Command, ServiceCommandError> {
    let rawFields = [draft.exportDestination, draft.dataDir, draft.portText, draft.exportTime]
    if containsNul(rawFields) { return .failure(.nulByte) }

    var args = [settings.listensmith, "store", "install"]
    let exportDestination = trimmed(draft.exportDestination)
    if !exportDestination.isEmpty { args.append("--export-destination=\(exportDestination)") }

    let dataDir = trimmed(draft.dataDir)
    if !dataDir.isEmpty { args.append("--data-dir=\(dataDir)") }

    let portText = trimmed(draft.portText)
    if !portText.isEmpty {
      guard isASCIIDigits(portText), let port = Int(portText), (1...65535).contains(port) else {
        return .failure(.invalidPort)
      }
      args.append("--port=\(port)")
    }

    let exportTime = trimmed(draft.exportTime)
    if !exportTime.isEmpty {
      guard isValidExportTime(exportTime) else { return .failure(.invalidExportTime) }
      args.append("--export-time=\(exportTime)")
    }

    return .success(
      Command(
        executable: settings.python, arguments: args, timeoutSeconds: defaultTimeoutSeconds))
  }

  /// Build `listensmith store uninstall`.
  public static func storeUninstall(settings: MonitorSettings) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.listensmith, "store", "uninstall"],
      timeoutSeconds: defaultTimeoutSeconds)
  }

  /// Validate `draft` and build `listensmith linernotes install`.
  public static func linernotesInstall(
    settings: MonitorSettings, draft: LinernotesServiceDraft
  ) -> Result<Command, ServiceCommandError> {
    if containsNul([draft.albumsDir]) { return .failure(.nulByte) }
    var args = [settings.listensmith, "linernotes", "install"]
    let albumsDir = trimmed(draft.albumsDir)
    if !albumsDir.isEmpty { args.append("--albums=\(albumsDir)") }
    if draft.daily { args.append("--daily") }
    return .success(
      Command(
        executable: settings.python, arguments: args, timeoutSeconds: defaultTimeoutSeconds))
  }

  /// Build `listensmith linernotes uninstall`.
  public static func linernotesUninstall(settings: MonitorSettings) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.listensmith, "linernotes", "uninstall"],
      timeoutSeconds: defaultTimeoutSeconds)
  }

  /// Validate `draft` and build `listensmith relay install`.
  public static func relayInstall(
    settings: MonitorSettings, draft: RelayServiceDraft
  ) -> Result<Command, ServiceCommandError> {
    if containsNul([draft.musicRootsText, draft.localName, draft.scrobblerPath]) {
      return .failure(.nulByte)
    }
    var args = [settings.listensmith, "relay", "install"]
    for line in draft.musicRootsText.split(whereSeparator: \.isNewline) {
      let root = trimmed(String(line))
      if !root.isEmpty { args.append("--music-root=\(root)") }
    }
    let localName = trimmed(draft.localName)
    if !localName.isEmpty { args.append("--local-name=\(localName)") }
    switch draft.bindMode {
    case .keepCurrent:
      break
    case .allInterfaces:
      args.append("--bind=")
    case .loopbackOnly:
      args.append("--bind=127.0.0.1")
    }
    let scrobblerPath = trimmed(draft.scrobblerPath)
    if !scrobblerPath.isEmpty { args.append("--scrobbler=\(scrobblerPath)") }
    return .success(
      Command(
        executable: settings.python, arguments: args, timeoutSeconds: defaultTimeoutSeconds))
  }

  /// Build `listensmith relay uninstall`.
  public static func relayUninstall(settings: MonitorSettings) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.listensmith, "relay", "uninstall"],
      timeoutSeconds: defaultTimeoutSeconds)
  }

  /// Validate `draft` and build `listensmith monitor install`.
  public static func monitorInstall(
    settings: MonitorSettings, draft: MonitorServiceDraft
  ) -> Result<Command, ServiceCommandError> {
    if containsNul([draft.scrobblerPath]) { return .failure(.nulByte) }
    var args = [settings.listensmith, "monitor", "install"]
    let scrobblerPath = trimmed(draft.scrobblerPath)
    if !scrobblerPath.isEmpty { args.append("--scrobbler=\(scrobblerPath)") }
    return .success(
      Command(
        executable: settings.python, arguments: args,
        timeoutSeconds: monitorInstallTimeoutSeconds))
  }

  /// Build `listensmith monitor uninstall`.
  public static func monitorUninstall(settings: MonitorSettings) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.listensmith, "monitor", "uninstall"],
      timeoutSeconds: defaultTimeoutSeconds)
  }

  /// Validate `draft` and build `listensmith apple-music install`.
  public static func appleMusicInstall(
    settings: MonitorSettings, draft: AppleMusicServiceDraft
  ) -> Result<Command, ServiceCommandError> {
    adapterInstall(
      role: "apple-music", settings: settings,
      storePortText: draft.storePortText, relayPortText: draft.relayPortText)
  }

  /// Build `listensmith apple-music uninstall`.
  public static func appleMusicUninstall(settings: MonitorSettings) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.listensmith, "apple-music", "uninstall"],
      timeoutSeconds: defaultTimeoutSeconds)
  }

  /// Validate `draft` and build `listensmith spotify install`.
  public static func spotifyInstall(
    settings: MonitorSettings, draft: SpotifyServiceDraft
  ) -> Result<Command, ServiceCommandError> {
    adapterInstall(
      role: "spotify", settings: settings,
      storePortText: draft.storePortText, relayPortText: draft.relayPortText)
  }

  /// Build `listensmith spotify uninstall`.
  public static func spotifyUninstall(settings: MonitorSettings) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.listensmith, "spotify", "uninstall"],
      timeoutSeconds: defaultTimeoutSeconds)
  }

  /// Validate `draft` and build `listensmith podcasts install`.
  public static func podcastsInstall(
    settings: MonitorSettings, draft: PodcastsServiceDraft
  ) -> Result<Command, ServiceCommandError> {
    adapterInstall(
      role: "podcasts", settings: settings,
      storePortText: draft.storePortText, relayPortText: draft.relayPortText)
  }

  /// Shared validator and command builder for opt-in adapter installs with store/relay ports.
  private static func adapterInstall(
    role: String, settings: MonitorSettings, storePortText: String, relayPortText: String
  ) -> Result<Command, ServiceCommandError> {
    if containsNul([storePortText, relayPortText]) { return .failure(.nulByte) }
    var args = [settings.listensmith, role, "install"]
    let storePort = trimmed(storePortText)
    if !storePort.isEmpty {
      guard isASCIIDigits(storePort), let port = Int(storePort), (1...65535).contains(port) else {
        return .failure(.invalidPort)
      }
      args.append("--store-port=\(port)")
    }
    let relayPort = trimmed(relayPortText)
    if !relayPort.isEmpty {
      guard isASCIIDigits(relayPort), let port = Int(relayPort), (1...65535).contains(port) else {
        return .failure(.invalidPort)
      }
      args.append("--relay-port=\(port)")
    }
    return .success(
      Command(
        executable: settings.python, arguments: args,
        timeoutSeconds: monitorInstallTimeoutSeconds))
  }

  /// Build `listensmith podcasts uninstall`.
  public static func podcastsUninstall(settings: MonitorSettings) -> Command {
    Command(
      executable: settings.python,
      arguments: [settings.listensmith, "podcasts", "uninstall"],
      timeoutSeconds: defaultTimeoutSeconds)
  }

  /// Derive the YouTube Music Chrome extension folder from `settings.listensmith`.
  public static func youtubeMusicExtensionURL(settings: MonitorSettings) -> URL {
    URL(fileURLWithPath: settings.listensmith)
      .deletingLastPathComponent()
      .appendingPathComponent("ytm_adapter")
      .appendingPathComponent("extension")
  }

  /// Format a finished `CommandOutcome` into a user-facing summary and output text.
  public static func outcomeMessage(
    label: String, outcome: CommandOutcome
  ) -> ServiceOutcomeSummary {
    switch outcome {
    case .exited(code: 0, let output, errorTail: _):
      return ServiceOutcomeSummary(
        succeeded: true, message: "\(label) succeeded.", output: decodedOutput(output))
    case .exited(let code, let output, errorTail: let tail):
      let stdoutText = decodedOutput(output)
      let trimmedTail = trimmed(tail)
      let message =
        trimmedTail.isEmpty
        ? "\(label) failed with exit code \(code)."
        : "\(label) failed (exit \(code)): \(trimmedTail)"
      return ServiceOutcomeSummary(
        succeeded: false, message: message, output: stdoutText.isEmpty ? trimmedTail : stdoutText)
    case .timedOut:
      return ServiceOutcomeSummary(succeeded: false, message: "\(label) timed out.", output: "")
    case .couldNotStart(let reason):
      return ServiceOutcomeSummary(
        succeeded: false, message: "Could not start \(label): \(reason)", output: "")
    }
  }

  /// Whether any string in `values` contains a NUL byte.
  private static func containsNul(_ values: [String]) -> Bool {
    values.contains { $0.contains("\0") }
  }

  /// Trim leading and trailing whitespace and newlines.
  private static func trimmed(_ text: String) -> String {
    text.trimmingCharacters(in: .whitespacesAndNewlines)
  }

  /// Lossy UTF-8 decode of command stdout, trimmed.
  private static func decodedOutput(_ data: Data) -> String {
    // Lossy UTF-8 decode preserves diagnostic text even if a tool emits non-UTF-8 bytes.
    // swiftlint:disable:next optional_data_string_conversion
    trimmed(String(decoding: data, as: UTF8.self))
  }

  /// Whether `text` is non-empty and consists strictly of ASCII digits (`0`–`9`).
  private static func isASCIIDigits<S: StringProtocol>(_ text: S) -> Bool {
    !text.isEmpty && text.unicodeScalars.allSatisfy { $0.value >= 0x30 && $0.value <= 0x39 }
  }

  /// Whether `raw` is a valid `HH:MM` 24-hour clock time (`00:00`–`23:59`).
  private static func isValidExportTime(_ raw: String) -> Bool {
    let parts = raw.split(separator: ":", omittingEmptySubsequences: false)
    guard parts.count == 2, parts[0].count == 2, parts[1].count == 2,
      isASCIIDigits(parts[0]), isASCIIDigits(parts[1]),
      let hour = Int(parts[0]), let minute = Int(parts[1]),
      (0...23).contains(hour), (0...59).contains(minute)
    else { return false }
    return true
  }
}
