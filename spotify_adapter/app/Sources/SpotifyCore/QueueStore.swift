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
  /// Maximum serialized `payload[0]` entry size in bytes (10 KiB store contract limit).
  public static let maxEntryBytes = 10_240
  /// Maximum on-disk queued record envelope size in bytes (10 KiB entry + 4 KiB envelope margin).
  public static let maxRecordBytes = 14_336

  private static let recordSuffix = ".json"
  private static let sidecarSuffix = ".why.json"
  private static let tempPrefix = ".tmp-"
  private static let listenedAtWidth = 10
  private static let pieceWidth = 3
  private static let minUnixSeconds = 1_033_430_400
  private static let maxUnixSeconds = 253_402_300_799
  private static let pieceRange = 1...999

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
  /// Records whose payload entry exceeds `maxEntryBytes` or whose envelope exceeds
  /// `maxRecordBytes` are written directly into `refusedDir` alongside a `.why.json` sidecar so
  /// they never block delivery.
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
    let entryBytes = try Self.payloadEntryByteCount(record)

    guard entryBytes <= Self.maxEntryBytes, data.count <= Self.maxRecordBytes else {
      let target = refusedDir.appendingPathComponent(filename)
      let sidecarData = Self.makeSidecarData(
        status: 413,
        body: Data(#"{"findings":["record larger than maxEntryBytes"]}"#.utf8)
      )
      try AtomicWrite.write(
        sidecarData,
        to: Self.sidecarURL(for: target, in: refusedDir),
        tempPrefix: Self.tempPrefix,
        makeError: QueueStoreError.posixError
      )
      try AtomicWrite.write(
        data,
        to: target,
        tempPrefix: Self.tempPrefix,
        makeError: QueueStoreError.posixError
      )
      return .refused(target)
    }

    let target = queueDir.appendingPathComponent(filename)
    try AtomicWrite.write(
      data,
      to: target,
      tempPrefix: Self.tempPrefix,
      makeError: QueueStoreError.posixError
    )
    return .queued(target)
  }

  /// Returns all pending record files in `queueDir`, sorted chronologically by filename.
  public func pending() throws -> [URL] {
    try Self.recordFiles(in: queueDir)
  }

  /// Reads a queued record file without following symlinks, rejecting files larger than
  /// `maxRecordBytes`.
  public func read(_ file: URL) throws -> Data {
    try AtomicWrite.readBounded(
      from: file,
      maxBytes: Self.maxRecordBytes,
      makeError: QueueStoreError.posixError,
      tooLargeError: QueueStoreError.recordTooLarge
    )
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
    try AtomicWrite.ensureDirectory(refusedDir)
    let target = refusedDir.appendingPathComponent(file.lastPathComponent)
    let sidecar = Self.sidecarURL(for: target, in: refusedDir)
    try AtomicWrite.write(
      Self.makeSidecarData(status: status, body: body),
      to: sidecar,
      tempPrefix: Self.tempPrefix,
      makeError: QueueStoreError.posixError
    )
    if rename(file.path, target.path) != 0 {
      throw QueueStoreError.posixError(call: "rename", code: errno)
    }
    try AtomicWrite.syncDirectory(refusedDir, makeError: QueueStoreError.posixError)
  }

  /// Number of pending records in `queueDir`.
  public func queueDepth() throws -> Int {
    try pending().count
  }

  /// Number of refused records in `refusedDir` (excluding `.why.json` sidecars).
  public func refusedCount() throws -> Int {
    try Self.recordFiles(in: refusedDir).count
  }

  private static func payloadEntryByteCount(_ record: [String: Any]) throws -> Int {
    guard let payload = record["payload"] as? [[String: Any]],
      let entry = payload.first
    else {  // coverage: ignore: single always sets payload[0]
      return Int.max
    }
    return try RecordBuilder.jsonData(entry).count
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
    var info = stat()
    guard lstat(directory.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR else {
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
}
