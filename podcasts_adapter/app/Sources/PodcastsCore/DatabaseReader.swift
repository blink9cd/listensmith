import Foundation
import SQLite3

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Errors raised while probing or reading Apple Podcasts' SQLite WAL database.
public enum DatabaseAccessError: Error, Equatable, Sendable {
  /// Full Disk Access or filesystem permissions denied access to the database directory or file.
  case permissionDenied
  /// The database file does not exist at the configured path.
  case notFound
  /// SQLite or the OS returned an unexpected error code and message.
  case sqliteError(Int32, String)
}

/// Size and nanosecond-resolution modification timestamp for a single file.
public struct FileStat: Equatable, Sendable {
  public let size: Int64
  public let mtimeSeconds: Int64
  public let mtimeNanoseconds: Int64

  public init(size: Int64, mtimeSeconds: Int64, mtimeNanoseconds: Int64) {
    self.size = size
    self.mtimeSeconds = mtimeSeconds
    self.mtimeNanoseconds = mtimeNanoseconds
  }
}

/// Combined `stat()` fingerprint of `MTLibrary.sqlite` and its optional `-wal` companion.
public struct FileSignature: Equatable, Sendable {
  public let mainFile: FileStat
  public let walFile: FileStat?

  public init(mainFile: FileStat, walFile: FileStat?) {
    self.mainFile = mainFile
    self.walFile = walFile
  }
}

/// Read-only interface to Apple Podcasts' `MTLibrary.sqlite` database.
public protocol PodcastsDatabaseReading: Sendable {
  /// Returns the current `(size, mtime)` signature of the database and its `-wal` file.
  func statSignature() throws -> FileSignature
  /// Reads all qualifying played or in-progress episodes from the database.
  func readPlayedEpisodes() throws -> [EpisodeRow]
  /// Reads all qualifying played or in-progress episodes along with a skipped-row count.
  func readPlayedEpisodesWithDiagnostics() throws -> EpisodeReadResult
}

extension PodcastsDatabaseReading {
  /// Default implementation wrapping `readPlayedEpisodes()` with zero skipped rows so minimal
  /// fake readers do not need to implement diagnostics.
  public func readPlayedEpisodesWithDiagnostics() throws -> EpisodeReadResult {
    EpisodeReadResult(episodes: try readPlayedEpisodes(), skippedRows: 0)
  }
}

/// System `SQLite3` reader for Apple Podcasts' WAL-mode `MTLibrary.sqlite`.
///
/// Opens the database read-only (`file:<path>?mode=ro`) with a 1-second busy timeout so active
/// playback frames in `-wal` are visible without blocking Apple Podcasts. When `-wal` exists
/// without `-shm` (e.g., Apple Podcasts is closed and SQLite cannot create `-shm` on a read-only
/// handle), falls back to copying `MTLibrary.sqlite*` into a private temporary directory, reading
/// from the copy, and removing the temporary directory immediately.
public struct SQLitePodcastsReader: PodcastsDatabaseReading {
  /// Default cumulative size cap (512 MiB) when copying `MTLibrary.sqlite` and its companions
  /// into a private temporary directory for missing-`-shm` WAL recovery.
  public static let defaultMaxTempCopyBytes: Int64 = 512 * 1024 * 1024
  private static let privateFileMode: mode_t = 0o600
  private static let copyChunkBytes = 64 * 1024
  internal static let permissionDeniedErrors: Set<Int32> = [EACCES, EPERM]
  private static let pinnedQuery = """
    SELECT
      e.ZUUID, e.ZSTORETRACKID, e.ZGUID, e.ZTITLE,
      p.ZTITLE, p.ZAUTHOR, m.ZDURATION, e.ZPLAYHEAD,
      e.ZPLAYSTATE, e.ZPLAYCOUNT, e.ZPLAYSTATEMANUALLYSET, e.ZLASTDATEPLAYED,
      e.ZARTWORKTEMPLATEURL, p.ZIMAGEURL, d.ZPLAINTEXT, d.ZTEXT,
      p.ZITEMDESCRIPTION, m.ZTRANSCRIPTIDENTIFIER, s.ZPLAYBACKRATE
    FROM ZMTEPISODE e
    LEFT JOIN ZMTPODCAST p ON e.ZPODCAST = p.Z_PK
    LEFT JOIN ZMTMEDIAENCLOSURE m ON e.ZCURRENTMEDIAENCLOSURE = m.Z_PK
    LEFT JOIN ZMTEPISODEDESCRIPTION d ON e.ZDESCRIPTIONOBJECT = d.Z_PK
    LEFT JOIN ZMTADVANCEDPLAYBACKSETTINGS s ON p.ZADVANCEDPLAYBACKSETTINGS = s.Z_PK
    WHERE e.ZLASTDATEPLAYED IS NOT NULL
      AND NOT (COALESCE(e.ZPLAYSTATEMANUALLYSET, 0) = 1 AND COALESCE(e.ZPLAYCOUNT, 0) = 0)
    """

  public let databaseURL: URL
  public let busyTimeoutMs: Int32
  public let tempRoot: URL
  public let maxTempCopyBytes: Int64

  public init(
    databaseURL: URL,
    busyTimeoutMs: Int32 = 1000,
    tempRoot: URL = FileManager.default.temporaryDirectory,
    maxTempCopyBytes: Int64 = SQLitePodcastsReader.defaultMaxTempCopyBytes
  ) {
    self.databaseURL = databaseURL
    self.busyTimeoutMs = busyTimeoutMs
    self.tempRoot = tempRoot
    self.maxTempCopyBytes = maxTempCopyBytes
  }

  /// Probes the database and `-wal` files with `stat()` for cheap change detection.
  public func statSignature() throws -> FileSignature {
    let mainStat = try Self.statFile(at: databaseURL.path, required: true)!
    let walStat = try Self.statFile(at: databaseURL.path + "-wal", required: false)
    return FileSignature(mainFile: mainStat, walFile: walStat)
  }

  /// Reads qualifying played or in-progress episodes, returning only valid rows.
  public func readPlayedEpisodes() throws -> [EpisodeRow] {
    try readPlayedEpisodesWithDiagnostics().episodes
  }

  /// Reads qualifying played or in-progress episodes along with a skipped-row diagnostic count.
  public func readPlayedEpisodesWithDiagnostics() throws -> EpisodeReadResult {
    // Probe with POSIX stat() first so EACCES/EPERM and ENOENT map cleanly before SQLite open.
    _ = try statSignature()

    // Avoid creating a -shm file in Apple Podcasts' container when -wal exists without -shm.
    if Self.needsMissingShmFallback(for: databaseURL) {
      if Self.isPermissionDenied(at: databaseURL.path) {
        throw DatabaseAccessError.permissionDenied
      }
      return try readViaTempCopy()
    }

    do {
      return try queryReadOnly(at: databaseURL)
    } catch DatabaseAccessError.sqliteError(let code, let message) {
      if Self.isAuthorizationError(code: code) {  // coverage: ignore: macOS TCC SQLITE_AUTH
        throw DatabaseAccessError.permissionDenied
      }
      let primaryCode = code & 0xFF
      if primaryCode == SQLITE_CANTOPEN || primaryCode == SQLITE_READONLY {
        if Self.isPermissionDenied(at: databaseURL.path) {
          throw DatabaseAccessError.permissionDenied
        }
        if Self.needsMissingShmFallback(for: databaseURL) {  // coverage: ignore: TOCTOU race
          return try readViaTempCopy()
        }
      }
      throw DatabaseAccessError.sqliteError(code, message)
    }
  }

  private func queryReadOnly(at url: URL) throws -> EpisodeReadResult {
    let uri = Self.sqliteReadOnlyURI(for: url.path)
    var database: OpaquePointer?
    let openRC = sqlite3_open_v2(uri, &database, SQLITE_OPEN_READONLY | SQLITE_OPEN_URI, nil)
    defer { sqlite3_close(database) }
    guard openRC == SQLITE_OK, let handle = database else {
      let message =
        database.flatMap { String(cString: sqlite3_errmsg($0)) }
        ?? "sqlite3_open_v2 failed"  // coverage: ignore: OOM nil handle
      throw DatabaseAccessError.sqliteError(openRC, message)
    }
    sqlite3_busy_timeout(handle, busyTimeoutMs)
    return try Self.executePinnedQuery(on: handle)
  }

  private func readViaTempCopy() throws -> EpisodeReadResult {
    let tempDir = tempRoot.appendingPathComponent(
      "podcasts-wal-fallback-\(UUID().uuidString)", isDirectory: true)
    let tempDirFD = try AtomicWrite.openPrivateDirectory(
      tempDir,
      makeError: { _, code in
        DatabaseAccessError.sqliteError(code, String(cString: strerror(code)))
      }
    )
    defer {
      _ = close(tempDirFD)
      try? FileManager.default.removeItem(at: tempDir)
    }

    let baseName = databaseURL.lastPathComponent
    let copiedDB = tempDir.appendingPathComponent(baseName)
    var remainingBudget = maxTempCopyBytes
    try Self.copyRegularFileBounded(
      fromPath: databaseURL.path, intoDirFD: tempDirFD,
      destName: baseName, required: true, remainingBudget: &remainingBudget
    )

    for suffix in ["-wal", "-shm"] {
      try Self.copyRegularFileBounded(
        fromPath: databaseURL.path + suffix, intoDirFD: tempDirFD,
        destName: baseName + suffix, required: false, remainingBudget: &remainingBudget
      )
    }

    // Open the private copy read-write so SQLite can create -shm and read uncommitted -wal frames.
    var database: OpaquePointer?
    let openRC = sqlite3_open_v2(copiedDB.path, &database, SQLITE_OPEN_READWRITE, nil)
    defer { sqlite3_close(database) }
    guard openRC == SQLITE_OK, let handle = database else {  // coverage: ignore: temp open
      let message =
        database.flatMap { String(cString: sqlite3_errmsg($0)) }  // coverage: ignore: temp open
        ?? "sqlite3_open_v2 failed"  // coverage: ignore: OOM nil handle
      throw DatabaseAccessError.sqliteError(openRC, message)
    }
    sqlite3_busy_timeout(handle, busyTimeoutMs)
    try Self.verifyQuickCheck(on: handle)
    return try Self.executePinnedQuery(on: handle)
  }

  private static func copyRegularFileBounded(
    fromPath srcPath: String, intoDirFD dirFD: Int32, destName: String,
    required: Bool, remainingBudget: inout Int64
  ) throws {
    let srcFD = open(srcPath, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    if srcFD < 0 {
      let err = errno
      if err == ENOENT {
        guard !required
        else {  // coverage: ignore: TOCTOU race after statSignature
          throw DatabaseAccessError.notFound
        }
        return
      }
      guard !permissionDeniedErrors.contains(err)
      else {  // coverage: ignore: TOCTOU race after isPermissionDenied
        throw DatabaseAccessError.permissionDenied
      }
      throw DatabaseAccessError.sqliteError(err, String(cString: strerror(err)))
    }
    defer { _ = close(srcFD) }

    var info = stat()
    guard fstat(srcFD, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else {
      throw DatabaseAccessError.sqliteError(EINVAL, "database file is not a regular file")
    }

    let dstFlags = O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC
    let dstFD = openat(dirFD, destName, dstFlags, privateFileMode)
    guard dstFD >= 0 else {  // coverage: ignore: temp file creation failure
      throw DatabaseAccessError.sqliteError(errno, String(cString: strerror(errno)))
    }
    defer { _ = close(dstFD) }

    try copyBoundedChunks(from: srcFD, to: dstFD, remainingBudget: &remainingBudget)
  }

  private static func copyBoundedChunks(
    from srcFD: Int32, to dstFD: Int32, remainingBudget: inout Int64
  ) throws {
    var buffer = [UInt8](repeating: 0, count: copyChunkBytes)
    while true {
      let count = read(srcFD, &buffer, buffer.count)
      guard count >= 0
      else {  // coverage: ignore: OS read failure unreachable without fault injection
        guard errno != EINTR
        else {  // coverage: ignore: EINTR retry unreachable without syscall injection
          continue
        }  // coverage: ignore: OS read failure unreachable without fault injection
        throw DatabaseAccessError.sqliteError(errno, String(cString: strerror(errno)))
      }
      if count == 0 { break }
      if Int64(count) > remainingBudget {
        throw DatabaseAccessError.sqliteError(EFBIG, "database exceeds temp copy size cap")
      }
      remainingBudget -= Int64(count)
      var offset = 0
      while offset < count {
        let written = buffer.withUnsafeBytes { raw in
          write(dstFD, raw.baseAddress!.advanced(by: offset), count - offset)
        }
        guard written >= 0
        else {  // coverage: ignore: OS write failure unreachable without fault injection
          guard errno != EINTR
          else {  // coverage: ignore: EINTR retry unreachable without syscall injection
            continue
          }  // coverage: ignore: OS write failure unreachable without fault injection
          throw DatabaseAccessError.sqliteError(errno, String(cString: strerror(errno)))
        }
        offset += written
      }
    }
  }

  internal static func verifyQuickCheck(on database: OpaquePointer) throws {
    var stmt: OpaquePointer?
    let prepareRC = sqlite3_prepare_v2(database, "PRAGMA quick_check(1);", -1, &stmt, nil)
    guard prepareRC == SQLITE_OK, let statement = stmt else {
      let message = String(cString: sqlite3_errmsg(database))
      throw DatabaseAccessError.sqliteError(prepareRC, message)
    }
    defer { sqlite3_finalize(statement) }

    let stepRC = sqlite3_step(statement)
    guard stepRC == SQLITE_ROW, let result = optionalText(statement, index: 0), result == "ok"
    else {
      let detail: String
      if stepRC == SQLITE_ROW {
        detail =
          optionalText(statement, index: 0)
          ?? "corrupt"  // coverage: ignore: PRAGMA quick_check text row is non-null
      } else {
        detail = String(cString: sqlite3_errmsg(database))
      }
      throw DatabaseAccessError.sqliteError(SQLITE_CORRUPT, "integrity check failed: \(detail)")
    }
  }

  private static func executePinnedQuery(on database: OpaquePointer) throws -> EpisodeReadResult {
    var stmt: OpaquePointer?
    let prepareRC = sqlite3_prepare_v2(database, pinnedQuery, -1, &stmt, nil)
    guard prepareRC == SQLITE_OK, let statement = stmt else {
      let message = String(cString: sqlite3_errmsg(database))
      throw DatabaseAccessError.sqliteError(prepareRC, message)
    }
    defer { sqlite3_finalize(statement) }

    var episodes: [EpisodeRow] = []
    var skippedRows = 0

    while true {
      let stepRC = sqlite3_step(statement)
      if stepRC == SQLITE_ROW {
        if let row = decodeEpisodeRow(from: statement) {
          episodes.append(row)
        } else {
          skippedRows += 1
        }
      } else if stepRC == SQLITE_DONE {
        break
      } else {  // coverage: ignore: sqlite3_step error
        let message = String(cString: sqlite3_errmsg(database))
        throw DatabaseAccessError.sqliteError(stepRC, message)
      }
    }

    return EpisodeReadResult(episodes: episodes, skippedRows: skippedRows)
  }
}

extension SQLitePodcastsReader {
  fileprivate static func decodeEpisodeRow(from stmt: OpaquePointer) -> EpisodeRow? {
    guard let uuid = nonEmptyText(stmt, index: 0),
      let episodeTitle = nonEmptyText(stmt, index: 3),
      let showTitle = nonEmptyText(stmt, index: 4)
    else {
      return nil
    }

    let storeTrackId = optionalInt64(stmt, index: 1)
    let guid = optionalText(stmt, index: 2)
    let author = optionalText(stmt, index: 5)
    let durationSeconds = optionalDouble(stmt, index: 6)
    let playheadSeconds = optionalDouble(stmt, index: 7) ?? 0.0
    let playState = Int(optionalInt64(stmt, index: 8) ?? 0)
    let playCount = Int(optionalInt64(stmt, index: 9) ?? 0)
    let manuallySet = (optionalInt64(stmt, index: 10) ?? 0) != 0
    guard let lastDatePlayedCoreData = optionalDouble(stmt, index: 11) else { return nil }
    let lastDatePlayedUnix = lastDatePlayedCoreData + EpisodeRow.coreDataEpochOffset
    let episodeArtworkTemplate = optionalText(stmt, index: 12)
    let podcastImageUrl = optionalText(stmt, index: 13)
    let episodeDescriptionPlain = optionalText(stmt, index: 14)
    let episodeDescriptionHTML = optionalText(stmt, index: 15)
    let showDescription = optionalText(stmt, index: 16)
    let transcriptIdentifier = optionalText(stmt, index: 17)
    let playbackRate = optionalDouble(stmt, index: 18)

    return EpisodeRow(
      uuid: uuid,
      storeTrackId: storeTrackId,
      guid: guid,
      episodeTitle: episodeTitle,
      showTitle: showTitle,
      author: author,
      durationSeconds: durationSeconds,
      playheadSeconds: playheadSeconds,
      playState: playState,
      playCount: playCount,
      manuallySet: manuallySet,
      lastDatePlayedUnix: lastDatePlayedUnix,
      episodeArtworkTemplate: episodeArtworkTemplate,
      podcastImageUrl: podcastImageUrl,
      episodeDescriptionPlain: episodeDescriptionPlain,
      episodeDescriptionHTML: episodeDescriptionHTML,
      showDescription: showDescription,
      transcriptIdentifier: transcriptIdentifier,
      playbackRate: playbackRate
    )
  }
}
