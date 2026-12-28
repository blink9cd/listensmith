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
  private static let privateFileMode: mode_t = 0o600
  private static let privateFolderMode: Int = 0o700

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
    try Self.writeAtomically(data, to: statusFile)
  }

  /// Reads and decodes `AdapterStatus` from `statusFile` without following symlinks.
  public func read() throws -> AdapterStatus {
    let data = try QueueStore.readBounded(
      from: statusFile,
      maxBytes: Self.maxStatusBytes,
      makeError: StatusStoreError.posixError,
      tooLargeError: StatusStoreError.posixError(call: "read", code: EFBIG)
    )
    return try JSONDecoder().decode(AdapterStatus.self, from: data)
  }

  private static func writeAtomically(_ data: Data, to destination: URL) throws {
    let directory = destination.deletingLastPathComponent()
    try FileManager.default.createDirectory(
      at: directory,
      withIntermediateDirectories: true,
      attributes: [.posixPermissions: privateFolderMode]
    )

    let tempURL = directory.appendingPathComponent(tempPrefix + UUID().uuidString)
    let flags = O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC
    let fileDescriptor = open(tempURL.path, flags, privateFileMode)
    guard fileDescriptor >= 0 else {
      throw StatusStoreError.posixError(call: "open", code: errno)
    }

    var renamed = false
    defer {
      if !renamed {
        _ = unlink(tempURL.path)
      }
    }

    do {
      defer { _ = close(fileDescriptor) }
      try writeAll(data, to: fileDescriptor)
      if fsync(fileDescriptor) != 0 {  // coverage: ignore: disk fsync error
        throw StatusStoreError.posixError(call: "fsync", code: errno)
      }
    }

    if rename(tempURL.path, destination.path) != 0 {
      throw StatusStoreError.posixError(call: "rename", code: errno)
    }
    renamed = true
  }

  private static func writeAll(_ data: Data, to fileDescriptor: Int32) throws {
    try data.withUnsafeBytes { raw in
      var offset = 0
      while offset < raw.count {
        guard let base = raw.baseAddress else {  // coverage: ignore: non-empty Data
          break
        }
        let written = posixWrite(fileDescriptor, base.advanced(by: offset), raw.count - offset)
        if written < 0 {  // coverage: ignore: disk write error or EINTR
          if errno == EINTR { continue }  // coverage: ignore: EINTR retry
          throw StatusStoreError.posixError(call: "write", code: errno)
        }
        offset += written
      }
    }
  }
}

/// Calls POSIX `write(2)` outside `StatusStore` so `StatusStore.write(_:)` does not shadow it.
private func posixWrite(_ fileDescriptor: Int32, _ buffer: UnsafeRawPointer, _ count: Int) -> Int {
  write(fileDescriptor, buffer, count)
}
