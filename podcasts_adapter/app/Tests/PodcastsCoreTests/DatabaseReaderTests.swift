import Foundation
import SQLite3
import Testing

@testable import PodcastsCore

private let testSchemaSQL = """
  PRAGMA journal_mode=WAL;
  CREATE TABLE ZMTADVANCEDPLAYBACKSETTINGS (
    Z_PK INTEGER PRIMARY KEY,
    ZPLAYBACKRATE FLOAT
  );
  CREATE TABLE ZMTEPISODEDESCRIPTION (
    Z_PK INTEGER PRIMARY KEY,
    ZPLAINTEXT TEXT,
    ZTEXT TEXT
  );
  CREATE TABLE ZMTPODCAST (
    Z_PK INTEGER PRIMARY KEY,
    ZTITLE TEXT,
    ZAUTHOR TEXT,
    ZIMAGEURL TEXT,
    ZITEMDESCRIPTION TEXT,
    ZADVANCEDPLAYBACKSETTINGS INTEGER
  );
  CREATE TABLE ZMTMEDIAENCLOSURE (
    Z_PK INTEGER PRIMARY KEY,
    ZDURATION FLOAT,
    ZTRANSCRIPTIDENTIFIER TEXT
  );
  CREATE TABLE ZMTEPISODE (
    Z_PK INTEGER PRIMARY KEY,
    ZUUID TEXT,
    ZSTORETRACKID INTEGER,
    ZGUID TEXT,
    ZTITLE TEXT,
    ZPODCAST INTEGER,
    ZCURRENTMEDIAENCLOSURE INTEGER,
    ZDESCRIPTIONOBJECT INTEGER,
    ZPLAYHEAD FLOAT,
    ZPLAYSTATE INTEGER,
    ZPLAYCOUNT INTEGER,
    ZPLAYSTATEMANUALLYSET INTEGER,
    ZLASTDATEPLAYED FLOAT,
    ZARTWORKTEMPLATEURL TEXT
  );
  """

private let joinAndFilterSeedSQL = """
  INSERT INTO ZMTADVANCEDPLAYBACKSETTINGS (Z_PK, ZPLAYBACKRATE) VALUES
    (100, 1.5);
  INSERT INTO ZMTEPISODEDESCRIPTION (Z_PK, ZPLAINTEXT, ZTEXT) VALUES
    (200, 'Plain episode notes.', '<p>HTML episode notes.</p>');
  INSERT INTO ZMTPODCAST (
    Z_PK, ZTITLE, ZAUTHOR, ZIMAGEURL, ZITEMDESCRIPTION, ZADVANCEDPLAYBACKSETTINGS
  ) VALUES
    (1, 'Example Show', 'Example Host', 'https://example.invalid/show.jpg',
     'Show description text.', 100);
  INSERT INTO ZMTMEDIAENCLOSURE (Z_PK, ZDURATION, ZTRANSCRIPTIDENTIFIER) VALUES
    (10, 3600.5, 'PodcastContent/v4/aa/bb/transcript');
  INSERT INTO ZMTEPISODE (
    Z_PK, ZUUID, ZSTORETRACKID, ZGUID, ZTITLE, ZPODCAST, ZCURRENTMEDIAENCLOSURE,
    ZDESCRIPTIONOBJECT, ZPLAYHEAD, ZPLAYSTATE, ZPLAYCOUNT, ZPLAYSTATEMANUALLYSET,
    ZLASTDATEPLAYED, ZARTWORKTEMPLATEURL
  ) VALUES
    (1, 'ep-valid', 1000808332992, 'guid-1', 'Episode One', 1, 10, 200,
     123.5, 1, 0, 0, 700000000.0, 'https://example.invalid/{w}x{h}bb.{f}'),
    (2, 'ep-null-date', 1000808332993, 'guid-2', 'Never Played', 1, 10, NULL,
     0.0, 2, 0, 0, NULL, NULL),
    (3, 'ep-manual-zero', 1000808332994, 'guid-3', 'Marked Played Bulk', 1, 10, NULL,
     0.0, 0, 0, 1, 700000100.0, NULL),
    (4, 'ep-manual-played', NULL, NULL, 'Replayed Episode', 1, NULL, NULL,
     45.0, 0, 1, 1, 700000200.0, NULL),
    (5, NULL, NULL, 'guid-5', 'Missing UUID', 1, 10, NULL,
     10.0, 1, 0, 0, 700000300.0, NULL),
    (6, 'ep-missing-show', NULL, 'guid-6', 'Orphan Episode', 999, 10, NULL,
     10.0, 1, 0, 0, 700000400.0, NULL);
  """

private func makeTempDir(prefix: String) throws -> URL {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("\(prefix)-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
  return dir
}

private func openWritableSQLite(at url: URL) throws -> OpaquePointer {
  var database: OpaquePointer?
  let resultCode = sqlite3_open_v2(
    url.path,
    &database,
    SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE,
    nil
  )
  guard resultCode == SQLITE_OK, let handle = database else {
    let msg = database.flatMap { String(cString: sqlite3_errmsg($0)) } ?? "open failed"
    sqlite3_close(database)
    throw DatabaseAccessError.sqliteError(resultCode, msg)
  }
  return handle
}

private func execSQL(_ database: OpaquePointer, _ sql: String) throws {
  var errMsg: UnsafeMutablePointer<CChar>?
  let resultCode = sqlite3_exec(database, sql, nil, nil, &errMsg)
  if resultCode != SQLITE_OK {
    let message = errMsg.map { String(cString: $0) } ?? "exec failed"
    sqlite3_free(errMsg)
    throw DatabaseAccessError.sqliteError(resultCode, message)
  }
}

private func createSeededDatabase(at dbURL: URL) throws -> OpaquePointer {
  let database = try openWritableSQLite(at: dbURL)
  try execSQL(database, testSchemaSQL)
  try execSQL(database, "PRAGMA wal_autocheckpoint=0;")
  return database
}

@Test func readerJoinsEnclosureConvertsTimestampsAndFiltersExcludedRows() throws {
  let dir = try makeTempDir(prefix: "podcasts-db-join")
  defer { try? FileManager.default.removeItem(at: dir) }

  let dbURL = dir.appendingPathComponent("MTLibrary.sqlite")
  let database = try createSeededDatabase(at: dbURL)
  defer { sqlite3_close(database) }
  try execSQL(database, joinAndFilterSeedSQL)

  let reader = SQLitePodcastsReader(databaseURL: dbURL)
  let result = try reader.readPlayedEpisodesWithDiagnostics()
  #expect(result.skippedRows == 2)
  #expect(result.episodes.count == 2)

  let byUUID = Dictionary(uniqueKeysWithValues: result.episodes.map { ($0.uuid, $0) })
  let first = try #require(byUUID["ep-valid"])
  #expect(first.storeTrackId == 1_000_808_332_992)
  #expect(first.guid == "guid-1")
  #expect(first.episodeTitle == "Episode One")
  #expect(first.showTitle == "Example Show")
  #expect(first.author == "Example Host")
  #expect(first.durationSeconds == 3600.5)
  #expect(first.playheadSeconds == 123.5)
  #expect(first.playState == 1)
  #expect(first.playCount == 0)
  #expect(first.manuallySet == false)
  #expect(first.lastDatePlayedUnix == 700_000_000.0 + EpisodeRow.coreDataEpochOffset)
  #expect(first.episodeArtworkTemplate == "https://example.invalid/{w}x{h}bb.{f}")
  #expect(first.podcastImageUrl == "https://example.invalid/show.jpg")
  #expect(first.episodeDescriptionPlain == "Plain episode notes.")
  #expect(first.episodeDescriptionHTML == "<p>HTML episode notes.</p>")
  #expect(first.showDescription == "Show description text.")
  #expect(first.transcriptIdentifier == "PodcastContent/v4/aa/bb/transcript")
  #expect(first.playbackRate == 1.5)

  let replayed = try #require(byUUID["ep-manual-played"])
  #expect(replayed.storeTrackId == nil)
  #expect(replayed.durationSeconds == nil)
  #expect(replayed.episodeDescriptionPlain == nil)
  #expect(replayed.episodeDescriptionHTML == nil)
  #expect(replayed.transcriptIdentifier == nil)
  #expect(replayed.showDescription == "Show description text.")
  #expect(replayed.playbackRate == 1.5)
  #expect(replayed.playCount == 1)
  #expect(replayed.manuallySet == true)
  #expect(replayed.lastDatePlayedUnix == 700_000_200.0 + EpisodeRow.coreDataEpochOffset)
}

@Test func readerSeesFreshUncommittedWALFramesViaReadOnlyMode() throws {
  let dir = try makeTempDir(prefix: "podcasts-db-wal")
  defer { try? FileManager.default.removeItem(at: dir) }

  let dbURL = dir.appendingPathComponent("MTLibrary.sqlite")
  let database = try createSeededDatabase(at: dbURL)
  defer { sqlite3_close(database) }

  try execSQL(
    database,
    """
    INSERT INTO ZMTPODCAST (Z_PK, ZTITLE) VALUES (1, 'Live Show');
    INSERT INTO ZMTMEDIAENCLOSURE (Z_PK, ZDURATION) VALUES (1, 1800.0);
    INSERT INTO ZMTEPISODE (
      Z_PK, ZUUID, ZTITLE, ZPODCAST, ZCURRENTMEDIAENCLOSURE,
      ZPLAYHEAD, ZPLAYSTATE, ZPLAYCOUNT, ZPLAYSTATEMANUALLYSET, ZLASTDATEPLAYED
    ) VALUES (1, 'ep-live', 'Live Ep', 1, 1, 10.0, 1, 0, 0, 710000000.0);
    """
  )
  // Checkpoint baseline, then write a fresh frame that stays strictly in -wal.
  try execSQL(database, "PRAGMA wal_checkpoint(TRUNCATE);")

  let reader = SQLitePodcastsReader(databaseURL: dbURL)
  let before = try reader.readPlayedEpisodes()
  #expect(before.first?.playheadSeconds == 10.0)

  try execSQL(
    database,
    "UPDATE ZMTEPISODE SET ZPLAYHEAD = 25.0, ZLASTDATEPLAYED = 710000015.0 WHERE Z_PK = 1;"
  )
  let walURL = URL(fileURLWithPath: dbURL.path + "-wal")
  let walAttrs = try FileManager.default.attributesOfItem(atPath: walURL.path)
  let walSize = try #require(walAttrs[.size] as? NSNumber)
  #expect(walSize.intValue > 0)

  let after = try reader.readPlayedEpisodes()
  #expect(after.count == 1)
  #expect(after[0].playheadSeconds == 25.0)
  #expect(after[0].lastDatePlayedUnix == 710_000_015.0 + EpisodeRow.coreDataEpochOffset)
}

@Test func readerFallsBackToTempCopyWhenWALExistsWithoutSHMAndCleansUp() throws {
  let sourceDir = try makeTempDir(prefix: "podcasts-db-src")
  let snapshotDir = try makeTempDir(prefix: "podcasts-db-noshm")
  let tempRoot = try makeTempDir(prefix: "podcasts-db-tmproot")
  defer {
    try? FileManager.default.setAttributes(
      [.posixPermissions: 0o700],
      ofItemAtPath: snapshotDir.path
    )
    try? FileManager.default.removeItem(at: sourceDir)
    try? FileManager.default.removeItem(at: snapshotDir)
    try? FileManager.default.removeItem(at: tempRoot)
  }

  let sourceDB = sourceDir.appendingPathComponent("MTLibrary.sqlite")
  let database = try createSeededDatabase(at: sourceDB)
  defer { sqlite3_close(database) }

  try execSQL(
    database,
    """
    INSERT INTO ZMTPODCAST (Z_PK, ZTITLE) VALUES (1, 'Fallback Show');
    INSERT INTO ZMTMEDIAENCLOSURE (Z_PK, ZDURATION) VALUES (1, 900.0);
    INSERT INTO ZMTEPISODE (
      Z_PK, ZUUID, ZTITLE, ZPODCAST, ZCURRENTMEDIAENCLOSURE,
      ZPLAYHEAD, ZPLAYSTATE, ZPLAYCOUNT, ZPLAYSTATEMANUALLYSET, ZLASTDATEPLAYED
    ) VALUES (1, 'ep-fallback', 'Fallback Ep', 1, 1, 5.0, 1, 0, 0, 720000000.0);
    """
  )
  try execSQL(database, "PRAGMA wal_checkpoint(TRUNCATE);")
  try execSQL(
    database,
    "UPDATE ZMTEPISODE SET ZPLAYHEAD = 88.0, ZLASTDATEPLAYED = 720000083.0 WHERE Z_PK = 1;"
  )

  // Copy .sqlite and -wal WITHOUT -shm into a read-only directory.
  let snapDB = snapshotDir.appendingPathComponent("MTLibrary.sqlite")
  let snapWAL = snapshotDir.appendingPathComponent("MTLibrary.sqlite-wal")
  let snapSHM = snapshotDir.appendingPathComponent("MTLibrary.sqlite-shm")
  try FileManager.default.copyItem(at: sourceDB, to: snapDB)
  try FileManager.default.copyItem(
    at: URL(fileURLWithPath: sourceDB.path + "-wal"),
    to: snapWAL
  )
  try FileManager.default.setAttributes([.posixPermissions: 0o555], ofItemAtPath: snapshotDir.path)
  #expect(!FileManager.default.fileExists(atPath: snapSHM.path))

  let reader = SQLitePodcastsReader(databaseURL: snapDB, tempRoot: tempRoot)
  let rows = try reader.readPlayedEpisodes()
  #expect(rows.count == 1)
  #expect(rows[0].uuid == "ep-fallback")
  #expect(rows[0].playheadSeconds == 88.0)

  // Original snapshot directory must remain untouched (no -shm created there).
  #expect(!FileManager.default.fileExists(atPath: snapSHM.path))

  // Temp directory must be cleaned up immediately after reading.
  let remaining = try FileManager.default.contentsOfDirectory(atPath: tempRoot.path)
  #expect(remaining.isEmpty)
}

@Test func readerReportsPermissionDeniedAndNotFoundErrors() throws {
  let dir = try makeTempDir(prefix: "podcasts-db-perm")
  defer {
    try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: dir.path)
    try? FileManager.default.removeItem(at: dir)
  }

  let missingReader = SQLitePodcastsReader(
    databaseURL: dir.appendingPathComponent("DoesNotExist.sqlite")
  )
  #expect(throws: DatabaseAccessError.notFound) {
    try missingReader.statSignature()
  }
  #expect(throws: DatabaseAccessError.notFound) {
    try missingReader.readPlayedEpisodes()
  }

  let lockedDir = dir.appendingPathComponent("locked", isDirectory: true)
  try FileManager.default.createDirectory(at: lockedDir, withIntermediateDirectories: true)
  let lockedDB = lockedDir.appendingPathComponent("MTLibrary.sqlite")
  try Data().write(to: lockedDB)
  try FileManager.default.setAttributes([.posixPermissions: 0o000], ofItemAtPath: lockedDir.path)
  defer {
    try? FileManager.default.setAttributes(
      [.posixPermissions: 0o700],
      ofItemAtPath: lockedDir.path
    )
  }

  let lockedReader = SQLitePodcastsReader(databaseURL: lockedDB)
  #expect(throws: DatabaseAccessError.permissionDenied) {
    try lockedReader.statSignature()
  }
  #expect(throws: DatabaseAccessError.permissionDenied) {
    try lockedReader.readPlayedEpisodes()
  }
}

@Test func statSignatureDetectsWALSizeAndMtimeChanges() throws {
  let dir = try makeTempDir(prefix: "podcasts-db-stat")
  defer { try? FileManager.default.removeItem(at: dir) }

  let dbURL = dir.appendingPathComponent("MTLibrary.sqlite")
  let database = try createSeededDatabase(at: dbURL)
  defer { sqlite3_close(database) }

  try execSQL(
    database,
    """
    INSERT INTO ZMTPODCAST (Z_PK, ZTITLE) VALUES (1, 'Stat Show');
    INSERT INTO ZMTEPISODE (
      Z_PK, ZUUID, ZTITLE, ZPODCAST, ZPLAYHEAD, ZPLAYSTATE, ZPLAYCOUNT,
      ZPLAYSTATEMANUALLYSET, ZLASTDATEPLAYED
    ) VALUES (1, 'ep-stat', 'Stat Ep', 1, 1.0, 1, 0, 0, 730000000.0);
    """
  )

  let reader = SQLitePodcastsReader(databaseURL: dbURL)
  let sig1 = try reader.statSignature()
  #expect(sig1.walFile != nil)

  try execSQL(
    database,
    "UPDATE ZMTEPISODE SET ZPLAYHEAD = 20.0, ZLASTDATEPLAYED = 730000020.0 WHERE Z_PK = 1;"
  )
  let sig2 = try reader.statSignature()
  #expect(sig2 != sig1)
  #expect(sig2.walFile != sig1.walFile)
}

@Test func sqliteAuthAndPermMapToPermissionDenied() {
  #expect(SQLitePodcastsReader.isAuthorizationError(code: SQLITE_AUTH))
  #expect(SQLitePodcastsReader.isAuthorizationError(code: SQLITE_PERM))
  #expect(SQLitePodcastsReader.isAuthorizationError(code: SQLITE_AUTH | (1 << 8)))
  #expect(!SQLitePodcastsReader.isAuthorizationError(code: SQLITE_BUSY))
  #expect(!SQLitePodcastsReader.isAuthorizationError(code: SQLITE_ERROR))
}
