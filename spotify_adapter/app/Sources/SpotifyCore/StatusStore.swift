import Foundation

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Errors thrown by `StatusStore` when persisting or reading `state/status.json`.
public enum StatusStoreError: Error, Equatable, Sendable {
  /// A POSIX file operation failed with `errno`.
  case posixError(call: String, code: Int32)
}

/// Health snapshot written atomically to `state/status.json` for `listensmith spotify status`.
public struct AdapterStatus: Codable, Equatable, Sendable {
  public var running: Bool
  public var automationState: AutomationState
  public var spotifyRunning: Bool
  public var queueDepth: Int
  public var refusedCount: Int
  public var droppedNotices: Int
  public var lastStoreOkAt: Double?
  public var lastRelayOkAt: Double?
  public var lastError: String?
  public var updatedAt: Double

  public init(
    running: Bool,
    automationState: AutomationState,
    spotifyRunning: Bool,
    queueDepth: Int,
    refusedCount: Int,
    droppedNotices: Int,
    lastStoreOkAt: Double? = nil,
    lastRelayOkAt: Double? = nil,
    lastError: String? = nil,
    updatedAt: Double
  ) {
    self.running = running
    self.automationState = automationState
    self.spotifyRunning = spotifyRunning
    self.queueDepth = queueDepth
    self.refusedCount = refusedCount
    self.droppedNotices = droppedNotices
    self.lastStoreOkAt = lastStoreOkAt
    self.lastRelayOkAt = lastRelayOkAt
    self.lastError = lastError
    self.updatedAt = updatedAt
  }

  private enum CodingKeys: String, CodingKey {
    case running
    case automationState = "automation_state"
    case spotifyRunning = "spotify_running"
    case queueDepth = "queue_depth"
    case refusedCount = "refused_count"
    case droppedNotices = "dropped_notices"
    case lastStoreOkAt = "last_store_ok_at"
    case lastRelayOkAt = "last_relay_ok_at"
    case lastError = "last_error"
    case updatedAt = "updated_at"
  }
}

/// Atomically writes and reads `state/status.json` using temp-file + `fsync` + `rename`.
public struct StatusStore: Sendable {
  /// Maximum number of bytes read from `status.json` (64 KiB).
  public static let maxStatusBytes = 64 * 1024
  private static let tempPrefix = ".status-tmp-"

  /// Destination path for `status.json`.
  public let statusFile: URL

  public init(statusFile: URL) {
    self.statusFile = statusFile
  }

  /// Encodes `status` as sorted JSON and replaces `statusFile` atomically.
  public func write(_ status: AdapterStatus) throws {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .prettyPrinted]
    let data = try encoder.encode(status)
    try AtomicWrite.write(
      data,
      to: statusFile,
      tempPrefix: Self.tempPrefix,
      makeError: StatusStoreError.posixError
    )
  }

  /// Reads and decodes `AdapterStatus` from `statusFile` without following symlinks.
  public func read() throws -> AdapterStatus {
    let data = try AtomicWrite.readBounded(
      from: statusFile,
      maxBytes: Self.maxStatusBytes,
      makeError: StatusStoreError.posixError,
      tooLargeError: StatusStoreError.posixError(call: "read", code: EFBIG)
    )
    return try JSONDecoder().decode(AdapterStatus.self, from: data)
  }
}
