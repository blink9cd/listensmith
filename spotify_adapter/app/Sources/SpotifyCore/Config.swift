import Foundation

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Validation and I/O errors raised while loading adapter configuration or the shared token.
public enum ConfigError: Error, Equatable, Sendable {
  /// A configured port was outside `1024...65535`, or `store_port` equaled `relay_port`.
  case invalidPort(name: String, value: Int)
  /// The JSON config file contained an unrecognized key.
  case unknownKey(String)
  /// A configured device label exceeded 64 characters or contained line breaks.
  case invalidDevice(String)
  /// A configured device type was not one of the controlled contract values.
  case invalidDeviceType(String)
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
  /// The shared token file was owned by another user or accessible to group/other users.
  case insecureToken
  /// The shared token file was not 64 lowercase hex characters with an optional trailing newline.
  case malformedToken
}

/// Optional opt-in device identity attached to emitted listen records.
public struct DeviceIdentity: Equatable, Sendable {
  public let device: String?
  public let deviceType: String?

  public init(device: String? = nil, deviceType: String? = nil) {
    self.device = device
    self.deviceType = deviceType
  }
}

/// Runtime file and directory layout for the Spotify adapter.
///
/// Defaults resolve relative to `home`:
/// - `~/.config/listensmith/spotify.json`
/// - `~/.config/listensmith/token`
/// - `~/Library/Application Support/listensmith/spotify/{queue,refused,state,logs}`
public struct AdapterPaths: Equatable, Sendable {
  public let configFile: URL
  public let tokenFile: URL
  public let dataDir: URL
  public let queueDir: URL
  public let refusedDir: URL
  public let stateDir: URL
  public let logsDir: URL
  public let statusFile: URL
  public let lockFile: URL

  public init(home: URL = FileManager.default.homeDirectoryForCurrentUser) {
    let configDir = home.appendingPathComponent(".config/listensmith", isDirectory: true)
    let dataRoot = home.appendingPathComponent(
      "Library/Application Support/listensmith/spotify",
      isDirectory: true
    )
    self.init(
      configFile: configDir.appendingPathComponent("spotify.json"),
      tokenFile: configDir.appendingPathComponent("token"),
      dataDir: dataRoot
    )
  }

  public init(configFile: URL, tokenFile: URL, dataDir: URL) {
    self.configFile = configFile
    self.tokenFile = tokenFile
    self.dataDir = dataDir
    self.queueDir = dataDir.appendingPathComponent("queue", isDirectory: true)
    self.refusedDir = dataDir.appendingPathComponent("refused", isDirectory: true)
    self.stateDir = dataDir.appendingPathComponent("state", isDirectory: true)
    self.logsDir = dataDir.appendingPathComponent("logs", isDirectory: true)
    self.statusFile = stateDir.appendingPathComponent("status.json")
    self.lockFile = stateDir.appendingPathComponent("adapter.lock")
  }

  /// Creates `{queue,refused,state,logs}` with owner-only (`0700`) permissions, refusing
  /// symlinks or group/other-accessible directories at or below `dataDir`.
  public func ensureDataDirectories() throws {
    try AtomicWrite.ensureDirectory(dataDir, owning: dataDir)
    for dir in [queueDir, refusedDir, stateDir, logsDir] {
      try AtomicWrite.ensureDirectory(dir, owning: dataDir)
    }
  }
}

/// Port and optional device configuration loaded from `~/.config/listensmith/spotify.json`.
public struct AdapterConfig: Equatable, Sendable {
  public static let defaultStorePort = 47_831
  public static let defaultRelayPort = 47_832
  public static let validPortRange = 1_024...65_535
  public static let maxDeviceLength = 64
  /// Maximum number of bytes read from `spotify.json` (64 KiB).
  public static let maxConfigBytes = 64 * 1024
  private static let knownKeys: Set<String> = [
    "store_port", "relay_port", "device", "device_type",
  ]
  public static let validDeviceTypes: Set<String> = [
    "desktop", "laptop", "phone", "tablet", "other",
  ]
  public static let adapterVersion = "0.1.0"
  public static let bundleIdentifier = "local.listensmith.spotify"

  private static let submitPath = "/1/submit-listens"

  public let storePort: Int
  public let relayPort: Int
  public let device: String?
  public let deviceType: String?

  public init(
    storePort: Int = defaultStorePort,
    relayPort: Int = defaultRelayPort,
    device: String? = nil,
    deviceType: String? = nil
  ) throws {
    guard Self.validPortRange.contains(storePort) else {
      throw ConfigError.invalidPort(name: "store_port", value: storePort)
    }
    guard Self.validPortRange.contains(relayPort) else {
      throw ConfigError.invalidPort(name: "relay_port", value: relayPort)
    }
    guard storePort != relayPort else {
      throw ConfigError.invalidPort(name: "relay_port", value: relayPort)
    }
    self.storePort = storePort
    self.relayPort = relayPort
    self.device = try Self.validateDevice(device)
    self.deviceType = try Self.validateDeviceType(deviceType)
  }

  /// Optional device identity snapshot derived from this configuration.
  public var deviceIdentity: DeviceIdentity {
    DeviceIdentity(device: device, deviceType: deviceType)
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

  /// Loopback URL for Listensmith `store` listen submission.
  public var storeSubmitURL: URL {
    URL(string: "http://127.0.0.1:\(storePort)\(Self.submitPath)")!
  }

  /// Loopback URL for Listensmith `relay` live `playing_now` updates.
  public var relaySubmitURL: URL {
    URL(string: "http://127.0.0.1:\(relayPort)\(Self.submitPath)")!
  }

  /// Loads `spotify.json` via `O_NOFOLLOW` with a 64 KiB cap, returning defaults if absent.
  public static func load(from url: URL) throws -> AdapterConfig {
    guard let data = try readBoundedConfigData(from: url) else {
      return try AdapterConfig()
    }
    guard let rawObject = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
      throw ConfigError.invalidConfigJSON
    }
    if let unknown = rawObject.keys.filter({ !Self.knownKeys.contains($0) }).sorted().first {
      throw ConfigError.unknownKey(unknown)
    }
    let raw: RawAdapterConfig
    do {
      raw = try JSONDecoder().decode(RawAdapterConfig.self, from: data)
    } catch {
      throw ConfigError.invalidConfigJSON
    }
    return try AdapterConfig(
      storePort: raw.storePort ?? defaultStorePort,
      relayPort: raw.relayPort ?? defaultRelayPort,
      device: raw.device,
      deviceType: raw.deviceType
    )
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

private struct RawAdapterConfig: Decodable {
  let storePort: Int?
  let relayPort: Int?
  let device: String?
  let deviceType: String?

  private enum CodingKeys: String, CodingKey {
    case storePort = "store_port"
    case relayPort = "relay_port"
    case device
    case deviceType = "device_type"
  }
}

/// Reads and validates the shared Listensmith bearer token from `~/.config/listensmith/token`.
public enum TokenLoader {
  /// Maximum number of bytes read from the shared bearer token file (4 KiB).
  public static let maxTokenBytes = 4 * 1024
  /// Required hex character length of a Listensmith bearer token (32 bytes encoded as hex).
  public static let tokenLength = 64
  private static let lowercaseHex = Set("0123456789abcdef".utf8)
  private static let groupOrOtherMask: mode_t = 0o077

  /// Returns the validated 64-char lowercase hex token stored at `url`, refusing symlinks,
  /// non-regular files, wrong ownership, group/other permissions, and oversized or malformed files.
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
    guard info.st_uid == getuid(), (info.st_mode & Self.groupOrOtherMask) == 0 else {
      throw ConfigError.insecureToken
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
    guard String(data: data, encoding: .utf8) != nil else {
      throw ConfigError.unreadableToken
    }
    if data.isEmpty
      || data.allSatisfy({ $0 == 0x20 || $0 == 0x09 || $0 == 0x0A || $0 == 0x0D })
    {
      throw ConfigError.emptyToken
    }
    let body = data.last == UInt8(ascii: "\n") ? data.dropLast() : data
    guard body.count == Self.tokenLength,
      body.allSatisfy(Self.lowercaseHex.contains),
      let token = String(bytes: body, encoding: .ascii)
    else {
      throw ConfigError.malformedToken
    }
    return token
  }
}
