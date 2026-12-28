import Foundation
import SQLite3
import Testing

@testable import PodcastsCore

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
