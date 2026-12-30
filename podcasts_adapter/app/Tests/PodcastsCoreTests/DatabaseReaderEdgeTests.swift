import Foundation
import SQLite3
import Testing

@testable import PodcastsCore

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

private struct MinimalProtocolReader: PodcastsDatabaseReading {
  func statSignature() throws -> FileSignature {
    FileSignature(
      mainFile: FileStat(size: 1, mtimeSeconds: 1, mtimeNanoseconds: 0),
      walFile: nil
    )
  }

  func readPlayedEpisodes() throws -> [EpisodeRow] { [] }
}

private func makeEdgeTempDir(prefix: String) throws -> URL {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("\(prefix)-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
  return dir
}

private func createSQLiteFile(at url: URL, sql: String) throws {
  var database: OpaquePointer?
  let openRC = sqlite3_open_v2(
    url.path,
    &database,
    SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE,
    nil
  )
  guard openRC == SQLITE_OK, let handle = database else {
    sqlite3_close(database)
    throw DatabaseAccessError.sqliteError(openRC, "open failed")
  }
  defer { sqlite3_close(handle) }
  var errMsg: UnsafeMutablePointer<CChar>?
  let execRC = sqlite3_exec(handle, sql, nil, nil, &errMsg)
  if execRC != SQLITE_OK {
    let message = errMsg.map { String(cString: $0) } ?? "exec failed"
    sqlite3_free(errMsg)
    throw DatabaseAccessError.sqliteError(execRC, message)
  }
}

private let plainNullsSchemaSQL = """
  CREATE TABLE ZMTADVANCEDPLAYBACKSETTINGS (Z_PK INTEGER PRIMARY KEY, ZPLAYBACKRATE FLOAT);
  CREATE TABLE ZMTEPISODEDESCRIPTION (Z_PK INTEGER PRIMARY KEY, ZPLAINTEXT TEXT, ZTEXT TEXT);
  CREATE TABLE ZMTPODCAST (
    Z_PK INTEGER PRIMARY KEY, ZTITLE TEXT, ZAUTHOR TEXT, ZIMAGEURL TEXT,
    ZITEMDESCRIPTION TEXT, ZADVANCEDPLAYBACKSETTINGS INTEGER
  );
  CREATE TABLE ZMTMEDIAENCLOSURE (
    Z_PK INTEGER PRIMARY KEY, ZDURATION FLOAT, ZTRANSCRIPTIDENTIFIER TEXT
  );
  CREATE TABLE ZMTEPISODE (
    Z_PK INTEGER PRIMARY KEY, ZUUID TEXT, ZSTORETRACKID INTEGER, ZGUID TEXT, ZTITLE TEXT,
    ZPODCAST INTEGER, ZCURRENTMEDIAENCLOSURE INTEGER, ZDESCRIPTIONOBJECT INTEGER,
    ZPLAYHEAD FLOAT, ZPLAYSTATE INTEGER, ZPLAYCOUNT INTEGER, ZPLAYSTATEMANUALLYSET INTEGER,
    ZLASTDATEPLAYED FLOAT, ZARTWORKTEMPLATEURL TEXT
  );
  INSERT INTO ZMTPODCAST (Z_PK, ZTITLE) VALUES (1, 'Nulls Show');
  INSERT INTO ZMTEPISODE (
    Z_PK, ZUUID, ZTITLE, ZPODCAST, ZPLAYHEAD, ZPLAYSTATE, ZPLAYCOUNT,
    ZPLAYSTATEMANUALLYSET, ZLASTDATEPLAYED
  ) VALUES (1, 'ep-nulls', 'Nulls Ep', 1, NULL, NULL, NULL, NULL, 700000000.0);
  INSERT INTO ZMTEPISODE (
    Z_PK, ZUUID, ZTITLE, ZPODCAST, ZLASTDATEPLAYED
  ) VALUES (2, 'ep-overflow', 'Overflow Ep', 1, 1e20);
  INSERT INTO ZMTEPISODE (
    Z_PK, ZUUID, ZTITLE, ZPODCAST, ZLASTDATEPLAYED
  ) VALUES (3, 'ep-badtype', 'Bad Type Ep', 1, 'not-a-number');
  """

@Test func readerHandlesDefaultDiagnosticsAndNullColumnsWithoutWAL() throws {
  let minimal = MinimalProtocolReader()
  let defaultDiag = try minimal.readPlayedEpisodesWithDiagnostics()
  #expect(defaultDiag.episodes.isEmpty)
  #expect(defaultDiag.skippedRows == 0)

  let dir = try makeEdgeTempDir(prefix: "podcasts-db-nulls")
  defer { try? FileManager.default.removeItem(at: dir) }

  let plainDB = dir.appendingPathComponent("Plain.sqlite")
  try createSQLiteFile(at: plainDB, sql: plainNullsSchemaSQL)

  let reader = SQLitePodcastsReader(databaseURL: plainDB)
  #expect(try reader.statSignature().walFile == nil)
  let rows = try reader.readPlayedEpisodes()
  #expect(rows.count == 1)
  #expect(rows[0].playheadSeconds == 0.0)
  #expect(rows[0].playState == 0)
  #expect(rows[0].playCount == 0)
  #expect(rows[0].manuallySet == false)
}

@Test func readerMapsFilePermissionsMissingTablesAndStatErrors() throws {
  let dir = try makeEdgeTempDir(prefix: "podcasts-db-errors")
  defer { try? FileManager.default.removeItem(at: dir) }

  let plainDB = dir.appendingPathComponent("Plain.sqlite")
  try createSQLiteFile(at: plainDB, sql: plainNullsSchemaSQL)

  // Unreadable .sqlite file (0o000) without -wal -> SQLITE_CANTOPEN maps to permissionDenied.
  let noReadDB = dir.appendingPathComponent("NoRead.sqlite")
  try FileManager.default.copyItem(at: plainDB, to: noReadDB)
  try FileManager.default.setAttributes([.posixPermissions: 0o000], ofItemAtPath: noReadDB.path)
  defer {
    try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: noReadDB.path)
  }
  #expect(throws: DatabaseAccessError.permissionDenied) {
    _ = try SQLitePodcastsReader(databaseURL: noReadDB).readPlayedEpisodes()
  }

  // Readable .sqlite + unreadable -wal (0o000) without -shm -> permissionDenied in fallback.
  let walPermDB = dir.appendingPathComponent("WalPerm.sqlite")
  let walPermWAL = dir.appendingPathComponent("WalPerm.sqlite-wal")
  try FileManager.default.copyItem(at: plainDB, to: walPermDB)
  try Data("wal".utf8).write(to: walPermWAL)
  try FileManager.default.setAttributes([.posixPermissions: 0o000], ofItemAtPath: walPermWAL.path)
  defer {
    try? FileManager.default.setAttributes(
      [.posixPermissions: 0o600],
      ofItemAtPath: walPermWAL.path
    )
  }
  #expect(throws: DatabaseAccessError.permissionDenied) {
    _ = try SQLitePodcastsReader(databaseURL: walPermDB).readPlayedEpisodes()
  }

  // Missing ZMTEPISODE table, directory passed as DB, and ENAMETOOLONG stat error.
  let emptyDB = dir.appendingPathComponent("Empty.sqlite")
  try createSQLiteFile(at: emptyDB, sql: "CREATE TABLE dummy (id INTEGER);")
  for badURL in [emptyDB, dir] {
    do {
      _ = try SQLitePodcastsReader(databaseURL: badURL).readPlayedEpisodes()
      Issue.record("expected sqliteError for \(badURL.lastPathComponent)")
    } catch DatabaseAccessError.sqliteError {
      // Expected.
    }
  }

  let tooLong = dir.appendingPathComponent(String(repeating: "x", count: 300))
  do {
    _ = try SQLitePodcastsReader(databaseURL: tooLong).statSignature()
    Issue.record("expected sqliteError for ENAMETOOLONG")
  } catch DatabaseAccessError.sqliteError {
    // Expected.
  }
}

@Test func readerEnforcesTempCopySizeCapAndIntegrityCheck() throws {
  let dir = try makeEdgeTempDir(prefix: "podcasts-db-temp-guards")
  defer { try? FileManager.default.removeItem(at: dir) }

  let dbURL = dir.appendingPathComponent("Capped.sqlite")
  try createSQLiteFile(at: dbURL, sql: plainNullsSchemaSQL)
  // Plant a -wal without -shm to force readViaTempCopy().
  let wal = dir.appendingPathComponent("Capped.sqlite-wal")
  try Data().write(to: wal)

  let tinyCapReader = SQLitePodcastsReader(databaseURL: dbURL, maxTempCopyBytes: 128)
  do {
    _ = try tinyCapReader.readPlayedEpisodes()
    Issue.record("expected sqliteError(EFBIG) when database exceeds maxTempCopyBytes")
  } catch DatabaseAccessError.sqliteError(let code, _) {
    #expect(code == EFBIG)
  }

  let corruptDB = dir.appendingPathComponent("Corrupt.sqlite")
  try Data("not-a-valid-sqlite-database".utf8).write(to: corruptDB)
  try Data().write(to: dir.appendingPathComponent("Corrupt.sqlite-wal"))
  do {
    _ = try SQLitePodcastsReader(databaseURL: corruptDB).readPlayedEpisodes()
    Issue.record("expected sqliteError when copied database fails quick_check")
  } catch DatabaseAccessError.sqliteError {
    // Expected.
  }

  // A symlinked -wal companion must be refused by O_NOFOLLOW during temp copy.
  let symDB = dir.appendingPathComponent("SymWal.sqlite")
  try FileManager.default.copyItem(at: dbURL, to: symDB)
  let realWal = dir.appendingPathComponent("real-wal")
  try Data("wal".utf8).write(to: realWal)
  let symWal = dir.appendingPathComponent("SymWal.sqlite-wal")
  try FileManager.default.createSymbolicLink(at: symWal, withDestinationURL: realWal)
  do {
    _ = try SQLitePodcastsReader(databaseURL: symDB).readPlayedEpisodes()
    Issue.record("expected sqliteError when -wal is a symlink")
  } catch DatabaseAccessError.sqliteError {
    // Expected.
  }
}

@Test func readerTempCopyRejectsBadTempRootDirWalAndCorruptBTree() throws {
  let dir = try makeEdgeTempDir(prefix: "podcasts-db-temp-edges")
  defer { try? FileManager.default.removeItem(at: dir) }

  let baseDB = dir.appendingPathComponent("Base.sqlite")
  try createSQLiteFile(at: baseDB, sql: plainNullsSchemaSQL)
  try Data().write(to: dir.appendingPathComponent("Base.sqlite-wal"))

  // Unwritable tempRoot file -> openPrivateDirectory failure maps through makeError.
  let tempRootFile = dir.appendingPathComponent("not-a-temp-dir")
  try Data("x".utf8).write(to: tempRootFile)
  do {
    _ = try SQLitePodcastsReader(databaseURL: baseDB, tempRoot: tempRootFile).readPlayedEpisodes()
    Issue.record("expected sqliteError when tempRoot is a regular file")
  } catch DatabaseAccessError.sqliteError {
    // Expected.
  }

  // Directory at -wal path -> fstat S_IFREG check fails with EINVAL.
  let dirWalDB = dir.appendingPathComponent("DirWal.sqlite")
  try FileManager.default.copyItem(at: baseDB, to: dirWalDB)
  try FileManager.default.createDirectory(
    at: dir.appendingPathComponent("DirWal.sqlite-wal"),
    withIntermediateDirectories: true
  )
  do {
    _ = try SQLitePodcastsReader(databaseURL: dirWalDB).readPlayedEpisodes()
    Issue.record("expected sqliteError when -wal is a directory")
  } catch DatabaseAccessError.sqliteError(let code, _) {
    #expect(code == EINVAL)
  }

  // Valid SQLite header with corrupted B-tree page -> PRAGMA quick_check(1) returns non-"ok" row.
  let btreeCorruptDB = dir.appendingPathComponent("BTreeCorrupt.sqlite")
  try FileManager.default.copyItem(at: baseDB, to: btreeCorruptDB)
  var bytes = try Data(contentsOf: btreeCorruptDB)
  let corruptStart = min(bytes.count, 4096)
  if corruptStart < bytes.count {
    for index in corruptStart..<bytes.count {
      bytes[index] = 0xFF
    }
    try bytes.write(to: btreeCorruptDB)
  }
  try Data().write(to: dir.appendingPathComponent("BTreeCorrupt.sqlite-wal"))
  do {
    _ = try SQLitePodcastsReader(databaseURL: btreeCorruptDB).readPlayedEpisodes()
    Issue.record("expected sqliteError when copied database fails quick_check row")
  } catch DatabaseAccessError.sqliteError(let code, _) {
    #expect(code == SQLITE_CORRUPT)
  }
}

@Test func verifyQuickCheckReportsStepFailureOnInterrupt() throws {
  var database: OpaquePointer?
  let openRC = sqlite3_open_v2(
    ":memory:", &database, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE, nil)
  defer { sqlite3_close(database) }
  let handle = try #require(openRC == SQLITE_OK ? database : nil)
  // Populate schema before installing the interrupt handler so prepare succeeds and step aborts.
  let execRC = sqlite3_exec(handle, "CREATE TABLE t(x); INSERT INTO t VALUES (1);", nil, nil, nil)
  #expect(execRC == SQLITE_OK)
  sqlite3_progress_handler(handle, 1, { _ in 1 }, nil)
  do {
    try SQLitePodcastsReader.verifyQuickCheck(on: handle)
    Issue.record("expected sqliteError when PRAGMA quick_check step is interrupted")
  } catch DatabaseAccessError.sqliteError(let code, let detail) {
    #expect(code == SQLITE_CORRUPT)
    #expect(detail == "integrity check failed: interrupted")
  }
}
