import Foundation

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Errors thrown by `QueueStore` when validating record names or performing file I/O.
public enum QueueStoreError: Error, Equatable, Sendable {
  /// The play identifier is not a valid lowercase UUID.
  case invalidPlayId
  /// The piece number is outside `1...999`.
  case invalidPiece
  /// A queued file exceeded `QueueStore.maxRecordBytes`.
  case recordTooLarge
  /// A POSIX file operation failed with `errno`.
  case posixError(call: String, code: Int32)
}

/// Outcome of enqueueing a `ClosedPlay` into `QueueStore`.
public enum EnqueuedResult: Equatable, Sendable {
  /// Written atomically into `queueDir` for delivery.
  case queued(URL)
  /// Written atomically into `refusedDir` alongside a `.why.json` sidecar (e.g. oversized).
  case refused(URL)

  /// Path of the written JSON file.
  public var file: URL {
    switch self {
    case .queued(let url), .refused(let url):
      return url
    }
  }
}

/// Durable, atomic on-disk queue for finished Spotify listens (`single` payloads).
///
/// Files are named `<listened_at, 10 digits>-<play_id>-<piece, 3 digits>.json` so lexical
/// sort order matches chronological listen order. Refused items are moved to `refusedDir`
/// alongside `<filename>.why.json`.
public struct QueueStore: Sendable {
  /// Maximum encoded record size in bytes (10 KiB store limit + 4 KiB envelope margin).
  public static let maxRecordBytes = 14_336

  private static let recordSuffix = ".json"
  private static let sidecarSuffix = ".why.json"
  private static let tempPrefix = ".tmp-"
  private static let listenedAtWidth = 10
  private static let pieceWidth = 3
  private static let minUnixSeconds = 1_033_430_400
  private static let maxUnixSeconds = 253_402_300_799
  private static let pieceRange = 1...999
  private static let privateFileMode: mode_t = 0o600
  private static let privateFolderMode: Int = 0o700

  /// Directory containing pending listen JSON files.
  public let queueDir: URL
  /// Directory containing refused listen JSON files and their `.why.json` sidecars.
  public let refusedDir: URL

  public init(queueDir: URL, refusedDir: URL) {
    self.queueDir = queueDir
    self.refusedDir = refusedDir
  }

  /// Returns the `.why.json` sidecar URL for a refused record file.
  public static func sidecarURL(for file: URL, in refusedDir: URL) -> URL {
    refusedDir.appendingPathComponent(file.lastPathComponent + sidecarSuffix)
  }

  /// Serializes `play` via `RecordBuilder.single` and writes it atomically.
  ///
  /// Records exceeding `maxRecordBytes` are written directly into `refusedDir` alongside a
  /// `.why.json` sidecar so they never block delivery.
  @discardableResult
  public func enqueue(
    _ play: ClosedPlay,
    version: String,
    device: String? = nil,
    deviceType: String? = nil
  ) throws -> EnqueuedResult {
    let filename = try Self.fileName(for: play)
    let record = RecordBuilder.single(
      play,
      version: version,
      device: device,
      deviceType: deviceType
    )
    let data = try RecordBuilder.jsonData(record)

    guard data.count <= Self.maxRecordBytes else {
      let target = refusedDir.appendingPathComponent(filename)
      let sidecarData = Self.makeSidecarData(
        status: 413,
        body: Data(#"{"findings":["record larger than maxRecordBytes"]}"#.utf8)
      )
      try Self.writeAtomically(sidecarData, to: Self.sidecarURL(for: target, in: refusedDir))
      try Self.writeAtomically(data, to: target)
      return .refused(target)
    }

    let target = queueDir.appendingPathComponent(filename)
    try Self.writeAtomically(data, to: target)
    return .queued(target)
  }

  /// Returns all pending record files in `queueDir`, sorted chronologically by filename.
  public func pending() throws -> [URL] {
    try Self.recordFiles(in: queueDir)
  }

  /// Reads a queued record file without following symlinks, rejecting files larger than
  /// `maxRecordBytes`.
  public func read(_ file: URL) throws -> Data {
    try Self.readBounded(
      from: file,
      maxBytes: Self.maxRecordBytes,
      makeError: QueueStoreError.posixError,
      tooLargeError: QueueStoreError.recordTooLarge
    )
  }

  /// Reads up to `maxBytes` from a regular file at `url` without following symlinks.
  static func readBounded<E: Error>(
    from url: URL,
    maxBytes: Int,
    makeError: (_ call: String, _ code: Int32) -> E,
    tooLargeError: E
  ) throws -> Data {
    let fileDescriptor = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard fileDescriptor >= 0 else {
      throw makeError("open", errno)
    }
    defer { _ = close(fileDescriptor) }

    var info = stat()
    guard fstat(fileDescriptor, &info) == 0 else {  // coverage: ignore: fstat on valid open fd
      throw makeError("fstat", errno)
    }
    guard (info.st_mode & S_IFMT) == S_IFREG else {
      throw makeError("fstat", EINVAL)
    }

    var data = Data()
    var buffer = [UInt8](repeating: 0, count: 4096)
    let limit = maxBytes + 1
    while data.count < limit {
      let remaining = min(buffer.count, limit - data.count)
      let count = posixRead(fileDescriptor, &buffer, remaining)
      if count < 0 {  // coverage: ignore: OS read failure or EINTR on open regular file
        if errno == EINTR { continue }  // coverage: ignore: EINTR retry
        throw makeError("read", errno)
      }
      if count == 0 {
        break
      }
      data.append(buffer, count: count)
    }
    guard data.count <= maxBytes else {
      throw tooLargeError
    }
    return data
  }

  /// Deletes a delivered record file. Missing files (`ENOENT`) are treated as already removed.
  public func remove(_ file: URL) throws {
    if unlink(file.path) != 0 && errno != ENOENT {
      throw QueueStoreError.posixError(call: "unlink", code: errno)
    }
  }

  /// Moves a refused record into `refusedDir` and writes `<filename>.why.json` atomically first.
  ///
  /// Writing the sidecar before renaming guarantees no refused record is ever left without
  /// an explanation if the rename fails.
  public func refuse(_ file: URL, status: Int, body: Data) throws {
    try Self.ensureDirectory(refusedDir)
    let target = refusedDir.appendingPathComponent(file.lastPathComponent)
    let sidecar = Self.sidecarURL(for: target, in: refusedDir)
    try Self.writeAtomically(Self.makeSidecarData(status: status, body: body), to: sidecar)
    if rename(file.path, target.path) != 0 {
      throw QueueStoreError.posixError(call: "rename", code: errno)
    }
  }

  /// Number of pending records in `queueDir`.
  public func queueDepth() throws -> Int {
    try pending().count
  }

  /// Number of refused records in `refusedDir` (excluding `.why.json` sidecars).
  public func refusedCount() throws -> Int {
    try Self.recordFiles(in: refusedDir).count
  }

  private static func fileName(for play: ClosedPlay) throws -> String {
    let playId = play.playId.lowercased()
    guard isValidPlayId(playId) else { throw QueueStoreError.invalidPlayId }
    guard pieceRange.contains(play.piece) else { throw QueueStoreError.invalidPiece }
    let listenedAt = zeroPadded(clampedListenedAt(play.startedAt), width: listenedAtWidth)
    let piece = zeroPadded(play.piece, width: pieceWidth)
    return "\(listenedAt)-\(playId)-\(piece)\(recordSuffix)"
  }

  private static func isValidPlayId(_ value: String) -> Bool {
    value.wholeMatch(of: /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/) != nil
  }

  private static func clampedListenedAt(_ startedAt: Double) -> Int {
    guard startedAt.isFinite else { return minUnixSeconds }
    let floored = startedAt.rounded(.down)
    if floored < Double(minUnixSeconds) { return minUnixSeconds }
    if floored > Double(maxUnixSeconds) { return maxUnixSeconds }
    return Int(floored)
  }

  private static func zeroPadded(_ value: Int, width: Int) -> String {
    let digits = String(value)
    return String(repeating: "0", count: max(0, width - digits.count)) + digits
  }

  private static func recordFiles(in directory: URL) throws -> [URL] {
    var isDir: ObjCBool = false
    guard FileManager.default.fileExists(atPath: directory.path, isDirectory: &isDir),
      isDir.boolValue
    else {
      return []
    }
    let names = try FileManager.default.contentsOfDirectory(atPath: directory.path)
    return
      names
      .filter(isRecordName)
      .sorted()
      .map { directory.appendingPathComponent($0) }
  }

  private static func isRecordName(_ name: String) -> Bool {
    name.hasSuffix(recordSuffix) && !name.hasSuffix(sidecarSuffix) && !name.hasPrefix(".")
  }

  private static func makeSidecarData(status: Int, body: Data) -> Data {
    var payload: [String: Any] = ["status": status]
    if let json = try? JSONSerialization.jsonObject(with: body) as? [String: Any] {
      payload["body"] = json
    } else if let text = String(data: body, encoding: .utf8), !text.isEmpty {
      payload["body"] = text
    } else {
      payload["body"] = ""
    }
    guard
      let encoded = try? JSONSerialization.data(
        withJSONObject: payload, options: [.sortedKeys]
      )
    else {  // coverage: ignore: JSONSerialization cannot fail here
      return Data(#"{"status":0,"body":"unreadable"}"#.utf8)
    }
    return encoded
  }

  private static func ensureDirectory(_ directory: URL) throws {
    try FileManager.default.createDirectory(
      at: directory,
      withIntermediateDirectories: true,
      attributes: [.posixPermissions: privateFolderMode]
    )
  }

  /// Writes `data` to a private temp file in the same directory, flushes it, and atomically renames.
  private static func writeAtomically(_ data: Data, to destination: URL) throws {
    let directory = destination.deletingLastPathComponent()
    try ensureDirectory(directory)

    let tempURL = directory.appendingPathComponent(tempPrefix + UUID().uuidString)
    let flags = O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC
    let fileDescriptor = open(tempURL.path, flags, privateFileMode)
    guard fileDescriptor >= 0 else {
      throw QueueStoreError.posixError(call: "open", code: errno)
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
        throw QueueStoreError.posixError(call: "fsync", code: errno)
      }
    }

    if rename(tempURL.path, destination.path) != 0 {
      throw QueueStoreError.posixError(call: "rename", code: errno)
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
        let written = write(fileDescriptor, base.advanced(by: offset), raw.count - offset)
        if written < 0 {  // coverage: ignore: disk write error or EINTR
          if errno == EINTR { continue }  // coverage: ignore: EINTR retry
          throw QueueStoreError.posixError(call: "write", code: errno)
        }
        offset += written
      }
    }
  }
}

private func posixRead(
  _ fileDescriptor: Int32, _ buffer: UnsafeMutableRawPointer, _ count: Int
) -> Int {
  read(fileDescriptor, buffer, count)
}
