import Foundation

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Validation and I/O errors raised while loading adapter configuration or the shared token.
public enum ConfigError: Error, Equatable, Sendable {
  /// A configured port was outside `1...65535`.
  case invalidPort(name: String, value: Int)
  /// A configured device label exceeded 64 characters or contained line breaks.
  case invalidDevice(String)
  /// A configured device type was not one of the controlled contract values.
  case invalidDeviceType(String)
  /// A configured transcript mode was not one of `lines`, `words`, or `off`.
  case invalidTranscriptMode(String)
  /// The JSON config file was not a valid object or had wrong field types.
  case invalidConfigJSON
  /// The config file exceeded `AdapterConfig.maxConfigBytes`.
  case configTooLarge(maxBytes: Int)
  /// The config file was a symlink, non-regular file, or otherwise unreadable.
  case unreadableConfig
  /// The shared token file did not exist.
  case missingToken
  /// The shared token file existed but was empty or whitespace-only.
  case emptyToken
  /// The shared token file was a symlink, non-regular file, invalid UTF-8, or unreadable.
  case unreadableToken
  /// The shared token file exceeded `TokenLoader.maxTokenBytes`.
  case tokenTooLarge(maxBytes: Int)
}

/// Controls whether Apple Podcasts transcripts are published as sentence lines, word-level
/// karaoke timings, or disabled entirely.
public enum TranscriptMode: String, Codable, Equatable, Sendable {
  case lines
  case words
  case off
}

/// Optional opt-in device identity attached to live Mac listen records.
public struct DeviceIdentity: Equatable, Sendable {
  public let device: String?
  public let deviceType: String?

  public init(device: String? = nil, deviceType: String? = nil) {
    self.device = device
    self.deviceType = deviceType
  }
}

/// Runtime file and directory layout for the Apple Podcasts adapter.
///
/// Defaults resolve relative to `home`:
/// - `~/.config/listensmith/podcasts.json`
/// - `~/.config/listensmith/token`
/// - `~/Library/Application Support/listensmith/podcasts/{queue,refused,state,logs}`
/// - `~/Library/Group Containers/243LU875E5.groups.com.apple.podcasts/Documents/MTLibrary.sqlite`
public struct AdapterPaths: Equatable, Sendable {
  private static let privateFolderMode: Int = 0o700
  private static let podcastsGroupContainer =
    "Library/Group Containers/243LU875E5.groups.com.apple.podcasts/Documents/MTLibrary.sqlite"

  public let configFile: URL
  public let tokenFile: URL
  public let dataDir: URL
  public let queueDir: URL
  public let refusedDir: URL
  public let stateDir: URL
  public let logsDir: URL
  public let statusFile: URL
  public let watermarkFile: URL
  public let defaultDatabaseFile: URL

  public init(home: URL = FileManager.default.homeDirectoryForCurrentUser) {
    let configDir = home.appendingPathComponent(".config/listensmith", isDirectory: true)
    let dataRoot = home.appendingPathComponent(
      "Library/Application Support/listensmith/podcasts",
      isDirectory: true
    )
    let defaultDB = home.appendingPathComponent(Self.podcastsGroupContainer)
    self.init(
      configFile: configDir.appendingPathComponent("podcasts.json"),
      tokenFile: configDir.appendingPathComponent("token"),
      dataDir: dataRoot,
      defaultDatabaseFile: defaultDB
    )
  }

  public init(
    configFile: URL,
    tokenFile: URL,
    dataDir: URL,
    defaultDatabaseFile: URL? = nil
  ) {
    self.configFile = configFile
    self.tokenFile = tokenFile
    self.dataDir = dataDir
    self.queueDir = dataDir.appendingPathComponent("queue", isDirectory: true)
    self.refusedDir = dataDir.appendingPathComponent("refused", isDirectory: true)
    self.stateDir = dataDir.appendingPathComponent("state", isDirectory: true)
    self.logsDir = dataDir.appendingPathComponent("logs", isDirectory: true)
    self.statusFile = stateDir.appendingPathComponent("status.json")
    self.watermarkFile = stateDir.appendingPathComponent("watermark.json")
    self.defaultDatabaseFile =
      defaultDatabaseFile
      ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
        Self.podcastsGroupContainer
      )
  }

  /// Creates `{queue,refused,state,logs}` with owner-only (`0700`) permissions.
  public func ensureDataDirectories() throws {
    for dir in [queueDir, refusedDir, stateDir, logsDir] {
      try FileManager.default.createDirectory(
        at: dir,
        withIntermediateDirectories: true,
        attributes: [.posixPermissions: Self.privateFolderMode]
      )
    }
  }
}

/// Port, optional device, and optional database override loaded from `podcasts.json`.
public struct AdapterConfig: Codable, Equatable, Sendable {
  public static let defaultStorePort = 47_831
  public static let defaultRelayPort = 47_832
  public static let validPortRange = 1...65_535
  public static let maxDeviceLength = 64
  /// Maximum number of bytes read from `podcasts.json` (64 KiB).
  public static let maxConfigBytes = 64 * 1024
  public static let validDeviceTypes: Set<String> = [
    "desktop", "laptop", "phone", "tablet", "other",
  ]
  public static let adapterVersion = "0.1.0"
  public static let bundleIdentifier = "local.listensmith.podcasts"

  private static let submitPath = "/1/submit-listens"
  private static let supplementPath = "/1/now-playing-supplement"

  public let storePort: Int
  public let relayPort: Int
  public let device: String?
  public let deviceType: String?
  public let dbPath: String?
  public let transcriptMode: TranscriptMode

  private enum CodingKeys: String, CodingKey {
    case storePort = "store_port"
    case relayPort = "relay_port"
    case device
    case deviceType = "device_type"
    case dbPath = "db_path"
    case transcriptMode = "transcript_mode"
  }

  public init(
    storePort: Int = defaultStorePort,
    relayPort: Int = defaultRelayPort,
    device: String? = nil,
    deviceType: String? = nil,
    dbPath: String? = nil,
    transcriptMode: TranscriptMode = .lines
  ) throws {
    guard Self.validPortRange.contains(storePort) else {
      throw ConfigError.invalidPort(name: "store_port", value: storePort)
    }
    guard Self.validPortRange.contains(relayPort) else {
      throw ConfigError.invalidPort(name: "relay_port", value: relayPort)
    }
    self.storePort = storePort
    self.relayPort = relayPort
    self.device = try Self.validateDevice(device)
    self.deviceType = try Self.validateDeviceType(deviceType)
    self.dbPath = Self.normalizePath(dbPath)
    self.transcriptMode = transcriptMode
  }

  public init(from decoder: Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    let storePort = try container.decodeIfPresent(Int.self, forKey: .storePort)
    let relayPort = try container.decodeIfPresent(Int.self, forKey: .relayPort)
    let device = try container.decodeIfPresent(String.self, forKey: .device)
    let deviceType = try container.decodeIfPresent(String.self, forKey: .deviceType)
    let dbPath = try container.decodeIfPresent(String.self, forKey: .dbPath)
    let rawTranscriptMode = try container.decodeIfPresent(String.self, forKey: .transcriptMode)
    let transcriptMode = try Self.validateTranscriptMode(rawTranscriptMode)
    try self.init(
      storePort: storePort ?? Self.defaultStorePort,
      relayPort: relayPort ?? Self.defaultRelayPort,
      device: device,
      deviceType: deviceType,
      dbPath: dbPath,
      transcriptMode: transcriptMode
    )
  }

  /// Optional device identity snapshot derived from this configuration.
  public var deviceIdentity: DeviceIdentity {
    DeviceIdentity(device: device, deviceType: deviceType)
  }

  /// Resolves the database URL from `dbPath` when configured, or falls back to `defaultURL`.
  public func resolvedDatabaseURL(defaultURL: URL) -> URL {
    guard let dbPath else {
      return defaultURL
    }
    let expanded = (dbPath as NSString).expandingTildeInPath
    return URL(fileURLWithPath: expanded)
  }

  /// Returns a trimmed, contract-valid device label, or `nil` when absent or invalid.
  public static func sanitizedDevice(_ raw: String?) -> String? {
    guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
      !trimmed.isEmpty,
      trimmed.count <= maxDeviceLength,
      !trimmed.contains(where: \.isNewline)
    else {
      return nil
    }
    return trimmed
  }

  /// Returns a trimmed, contract-valid device type, or `nil` when absent or invalid.
  public static func sanitizedDeviceType(_ raw: String?) -> String? {
    guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
      validDeviceTypes.contains(trimmed)
    else {
      return nil
    }
    return trimmed
  }

  private static func validateDevice(_ raw: String?) throws -> String? {
    guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty
    else {
      return nil
    }
    guard trimmed.count <= maxDeviceLength, !trimmed.contains(where: \.isNewline) else {
      throw ConfigError.invalidDevice(trimmed)
    }
    return trimmed
  }

  private static func validateDeviceType(_ raw: String?) throws -> String? {
    guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty
    else {
      return nil
    }
    guard validDeviceTypes.contains(trimmed) else {
      throw ConfigError.invalidDeviceType(trimmed)
    }
    return trimmed
  }

  private static func validateTranscriptMode(_ raw: String?) throws -> TranscriptMode {
    guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty
    else {
      return .lines
    }
    guard let mode = TranscriptMode(rawValue: trimmed.lowercased()) else {
      throw ConfigError.invalidTranscriptMode(trimmed)
    }
    return mode
  }

  private static func normalizePath(_ raw: String?) -> String? {
    guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty
    else {
      return nil
    }
    return trimmed
  }

  /// Loopback URL for Listensmith `store` listen submission.
  public var storeSubmitURL: URL {
    URL(string: "http://127.0.0.1:\(storePort)\(Self.submitPath)")!
  }

  /// Loopback URL for Listensmith `relay` live `playing_now` updates.
  public var relaySubmitURL: URL {
    URL(string: "http://127.0.0.1:\(relayPort)\(Self.submitPath)")!
  }

  /// Loopback URL for Listensmith `relay` live supplement updates (notes and transcripts).
  public var relaySupplementURL: URL {
    URL(string: "http://127.0.0.1:\(relayPort)\(Self.supplementPath)")!
  }

  /// Loads `podcasts.json` via `O_NOFOLLOW` with a 64 KiB cap, returning defaults if absent.
  public static func load(from url: URL) throws -> AdapterConfig {
    guard let data = try readBoundedConfigData(from: url) else {
      return try AdapterConfig()
    }
    do {
      return try JSONDecoder().decode(AdapterConfig.self, from: data)
    } catch let error as ConfigError {
      throw error
    } catch {
      throw ConfigError.invalidConfigJSON
    }
  }

  private static func readBoundedConfigData(from url: URL) throws -> Data? {
    let descriptor = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    if descriptor < 0 {
      if errno == ENOENT {
        return nil
      }
      throw ConfigError.unreadableConfig
    }
    defer { close(descriptor) }

    var info = stat()
    guard fstat(descriptor, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else {
      throw ConfigError.unreadableConfig
    }

    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: false)
    let data: Data
    do {
      data = try handle.read(upToCount: Self.maxConfigBytes + 1) ?? Data()
    } catch {  // coverage: ignore: OS read failure on open regular file
      throw ConfigError.unreadableConfig
    }
    if data.count > Self.maxConfigBytes {
      throw ConfigError.configTooLarge(maxBytes: Self.maxConfigBytes)
    }
    return data
  }
}

/// Reads and trims the shared Listensmith bearer token from `~/.config/listensmith/token`.
public enum TokenLoader {
  /// Maximum number of bytes read from the shared bearer token file (4 KiB).
  public static let maxTokenBytes = 4 * 1024

  /// Returns the trimmed non-empty token stored at `url`, refusing symlinks, non-regular
  /// files, and oversized files.
  public static func load(from url: URL) throws -> String {
    let descriptor = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    if descriptor < 0 {
      if errno == ENOENT {
        throw ConfigError.missingToken
      }
      throw ConfigError.unreadableToken
    }
    defer { close(descriptor) }

    var info = stat()
    guard fstat(descriptor, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else {
      throw ConfigError.unreadableToken
    }

    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: false)
    let data: Data
    do {
      data = try handle.read(upToCount: Self.maxTokenBytes + 1) ?? Data()
    } catch {  // coverage: ignore: OS read failure on open regular file
      throw ConfigError.unreadableToken
    }
    if data.count > Self.maxTokenBytes {
      throw ConfigError.tokenTooLarge(maxBytes: Self.maxTokenBytes)
    }
    guard let raw = String(data: data, encoding: .utf8) else {
      throw ConfigError.unreadableToken
    }
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else {
      throw ConfigError.emptyToken
    }
    return trimmed
  }
}
