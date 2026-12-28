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
  private static let privateFolderMode: Int = 0o700
  private static let permissionDeniedErrors: Set<Int32> = [EACCES, EPERM]
  private static let pinnedQuery = """
    SELECT
      e.ZUUID,
      e.ZSTORETRACKID,
      e.ZGUID,
      e.ZTITLE,
      p.ZTITLE,
      p.ZAUTHOR,
      m.ZDURATION,
      e.ZPLAYHEAD,
      e.ZPLAYSTATE,
      e.ZPLAYCOUNT,
      e.ZPLAYSTATEMANUALLYSET,
      e.ZLASTDATEPLAYED,
      e.ZARTWORKTEMPLATEURL,
      p.ZIMAGEURL,
      d.ZPLAINTEXT,
      d.ZTEXT,
      p.ZITEMDESCRIPTION,
      m.ZTRANSCRIPTIDENTIFIER,
      s.ZPLAYBACKRATE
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

  public init(
    databaseURL: URL,
    busyTimeoutMs: Int32 = 1000,
    tempRoot: URL = FileManager.default.temporaryDirectory
  ) {
    self.databaseURL = databaseURL
    self.busyTimeoutMs = busyTimeoutMs
    self.tempRoot = tempRoot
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
      "podcasts-wal-fallback-\(UUID().uuidString)",
      isDirectory: true
    )
    try FileManager.default.createDirectory(
      at: tempDir,
      withIntermediateDirectories: true,
      attributes: [.posixPermissions: Self.privateFolderMode]
    )
    defer { try? FileManager.default.removeItem(at: tempDir) }

    let baseName = databaseURL.lastPathComponent
    let copiedDB = tempDir.appendingPathComponent(baseName)
    try FileManager.default.copyItem(at: databaseURL, to: copiedDB)

    for suffix in ["-wal", "-shm"] {
      let companionSrc = URL(fileURLWithPath: databaseURL.path + suffix)
      if FileManager.default.fileExists(atPath: companionSrc.path) {
        let companionDst = tempDir.appendingPathComponent(baseName + suffix)
        try FileManager.default.copyItem(at: companionSrc, to: companionDst)
      }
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
    return try Self.executePinnedQuery(on: handle)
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

  fileprivate static func optionalText(_ stmt: OpaquePointer, index: Int32) -> String? {
    guard sqlite3_column_type(stmt, index) != SQLITE_NULL,
      let cString = sqlite3_column_text(stmt, index)
    else {
      return nil
    }
    return String(cString: cString)
  }

  fileprivate static func nonEmptyText(_ stmt: OpaquePointer, index: Int32) -> String? {
    guard let text = optionalText(stmt, index: index), !text.isEmpty else {
      return nil
    }
    return text
  }

  fileprivate static func optionalInt64(_ stmt: OpaquePointer, index: Int32) -> Int64? {
    guard sqlite3_column_type(stmt, index) != SQLITE_NULL else {
      return nil
    }
    return sqlite3_column_int64(stmt, index)
  }

  fileprivate static func optionalDouble(_ stmt: OpaquePointer, index: Int32) -> Double? {
    let colType = sqlite3_column_type(stmt, index)
    guard colType == SQLITE_FLOAT || colType == SQLITE_INTEGER else { return nil }
    let value = sqlite3_column_double(stmt, index)
    return (value.isFinite && abs(value) <= 1e15) ? value : nil
  }

  fileprivate static func sqliteReadOnlyURI(for path: String) -> String {
    let encoded =
      path
      .replacingOccurrences(of: "%", with: "%25")
      .replacingOccurrences(of: "?", with: "%3F")
      .replacingOccurrences(of: "#", with: "%23")
    return "file:\(encoded)?mode=ro"
  }

  fileprivate static func needsMissingShmFallback(for dbURL: URL) -> Bool {
    let fileManager = FileManager.default
    let walExists = fileManager.fileExists(atPath: dbURL.path + "-wal")
    let shmExists = fileManager.fileExists(atPath: dbURL.path + "-shm")
    return walExists && !shmExists
  }

  /// Returns true when a SQLite error code signals OS or TCC authorization denial.
  internal static func isAuthorizationError(code: Int32) -> Bool {
    let primary = code & 0xFF
    return primary == SQLITE_AUTH || primary == SQLITE_PERM
  }

  fileprivate static func canOpenReadOnly(at path: String) -> Int32? {
    let fileDescriptor = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC)
    if fileDescriptor >= 0 {
      close(fileDescriptor)
      return nil
    }
    return errno
  }

  fileprivate static func isPermissionDenied(at path: String) -> Bool {
    if let err = canOpenReadOnly(at: path) {
      return permissionDeniedErrors.contains(err)
    }
    let walPath = path + "-wal"
    if access(walPath, F_OK) == 0, let walErr = canOpenReadOnly(at: walPath) {
      return permissionDeniedErrors.contains(walErr)
    }
    return false
  }

  fileprivate static func statFile(at path: String, required: Bool) throws -> FileStat? {
    var info = stat()
    if stat(path, &info) == 0 {
      #if canImport(Darwin)
        let mtimeSec = Int64(info.st_mtimespec.tv_sec)
        let mtimeNsec = Int64(info.st_mtimespec.tv_nsec)
      #else
        let mtimeSec = Int64(info.st_mtim.tv_sec)
        let mtimeNsec = Int64(info.st_mtim.tv_nsec)
      #endif
      return FileStat(
        size: Int64(info.st_size),
        mtimeSeconds: mtimeSec,
        mtimeNanoseconds: mtimeNsec
      )
    }

    let err = errno
    if err == EACCES || err == EPERM {
      throw DatabaseAccessError.permissionDenied
    }
    if err == ENOENT || err == ENOTDIR {
      if required {
        throw DatabaseAccessError.notFound
      }
      return nil
    }
    throw DatabaseAccessError.sqliteError(err, String(cString: strerror(err)))
  }
}
