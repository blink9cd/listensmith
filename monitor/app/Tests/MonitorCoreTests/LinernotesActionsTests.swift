import Foundation
import Testing

import enum MenubarKitCore.CommandOutcome

@testable import MonitorCore

private let sampleListJSON = Data(
  """
  {
    "format": 1,
    "artists": [{
      "artist": "The Paper Lanterns",
      "state": "sure",
      "mbid": "00000000-0000-4000-8000-000000000001",
      "has_summary": true,
      "has_photo": true,
      "overridden": false
    }],
    "albums": [{
      "artist": "The Paper Lanterns",
      "album": "Harbor Lights",
      "state": "review",
      "mbid": null,
      "has_summary": false,
      "overridden": true
    }],
    "songs": [{
      "artist": "The Paper Lanterns",
      "title": "Low Water",
      "album": "Harbor Lights",
      "state": "sure",
      "mbid": "00000000-0000-4000-8000-000000000011",
      "has_summary": true,
      "overridden": false
    }, {
      "artist": "The Paper Lanterns",
      "title": "Single Cut",
      "album": null,
      "state": "pending",
      "mbid": null,
      "has_summary": false,
      "overridden": true
    }]
  }
  """.utf8)

private let sampleArtistShowJSON = Data(
  """
  {
    "format": 1,
    "kind": "artist",
    "artist": "The Paper Lanterns",
    "state": "sure",
    "mbid": "00000000-0000-4000-8000-000000000001",
    "summary": "An indie band from the coast.",
    "page_url": "https://example.org/wiki/The_Paper_Lanterns",
    "photo": "photos/00000000-0000-4000-8000-000000000001.jpg",
    "credit": {
      "license": "CC BY-SA 4.0",
      "author": "Sample Photographer",
      "source_url": "https://example.org/wiki/File:Band.jpg",
      "nonfree": false
    }
  }
  """.utf8)

private let sampleAlbumShowJSON = Data(
  """
  {
    "format": 1,
    "kind": "album",
    "artist": "The Paper Lanterns",
    "album": "Harbor Lights",
    "state": "sure",
    "mbid": "00000000-0000-4000-8000-000000000002",
    "year": 2021,
    "summary": "Recorded by the harbor.",
    "page_url": "https://example.org/wiki/Harbor_Lights",
    "tracks": ["Low Water", "Foghorn"]
  }
  """.utf8)

private let sampleSongShowJSON = Data(
  """
  {
    "format": 1,
    "kind": "song",
    "artist": "The Paper Lanterns",
    "title": "Low Water",
    "album": "Harbor Lights",
    "state": "sure",
    "mbid": "00000000-0000-4000-8000-000000000011",
    "writers": ["Alex Rivera"],
    "producers": ["Sam Chen"],
    "featuring": ["Guest Vocalist"],
    "summary": "Opening track.",
    "page_url": "file:///etc/passwd"
  }
  """.utf8)

@Test func buildsBulkAndWatchOnceCommands() throws {
  let basicBulk = try LinernotesActionCommands.bulkCommand(
    settings: Sample.settings, albums: nil, retryFailed: false
  ).get()
  #expect(basicBulk.executable == Sample.settings.python)
  #expect(basicBulk.arguments == [Sample.settings.listensmith, "linernotes", "bulk"])
  #expect(basicBulk.timeoutSeconds == LinernotesActionCommands.bulkTimeoutSeconds)

  let fullBulk = try LinernotesActionCommands.bulkCommand(
    settings: Sample.settings, albums: "  /opt/sample/albums  ", retryFailed: true
  ).get()
  #expect(
    fullBulk.arguments == [
      Sample.settings.listensmith, "linernotes", "bulk",
      "--albums=/opt/sample/albums", "--retry-failed",
    ])

  let blankAlbumsBulk = try LinernotesActionCommands.bulkCommand(
    settings: Sample.settings, albums: "   ", retryFailed: false
  ).get()
  #expect(blankAlbumsBulk.arguments == [Sample.settings.listensmith, "linernotes", "bulk"])

  #expect(
    LinernotesActionCommands.bulkCommand(
      settings: Sample.settings, albums: "/opt/bad\0dir", retryFailed: false)
      == .failure(.containsNUL("albums")))

  let watchCmd = LinernotesActionCommands.watchOnceCommand(settings: Sample.settings)
  #expect(watchCmd.executable == Sample.settings.python)
  #expect(watchCmd.arguments == [Sample.settings.listensmith, "linernotes", "watch", "--once"])
  #expect(watchCmd.timeoutSeconds == LinernotesActionCommands.watchOnceTimeoutSeconds)
}

@Test func buildsFetchCommands() throws {
  let mbid = "00000000-0000-4000-8000-000000000001"
  let fullCmd = try LinernotesActionCommands.fetchCommand(
    settings: Sample.settings,
    artist: "  -The Paper Lanterns  ",
    albums: ["  Harbor Lights ", "", "   ", "-Bonus EP"],
    mbid: " \(mbid.uppercased()) "
  ).get()
  #expect(fullCmd.executable == Sample.settings.python)
  #expect(
    fullCmd.arguments == [
      Sample.settings.listensmith, "linernotes", "fetch",
      "--artist=-The Paper Lanterns",
      "--album=Harbor Lights",
      "--album=-Bonus EP",
      "--mbid=\(mbid)",
    ])
  #expect(fullCmd.timeoutSeconds == LinernotesActionCommands.fetchTimeoutSeconds)

  let minimalCmd = try LinernotesActionCommands.fetchCommand(
    settings: Sample.settings, artist: "The Paper Lanterns", albums: [], mbid: "   "
  ).get()
  #expect(
    minimalCmd.arguments == [
      Sample.settings.listensmith, "linernotes", "fetch",
      "--artist=The Paper Lanterns",
    ])

  let nilMbidCmd = try LinernotesActionCommands.fetchCommand(
    settings: Sample.settings, artist: "The Paper Lanterns", albums: [], mbid: nil
  ).get()
  #expect(
    nilMbidCmd.arguments == [
      Sample.settings.listensmith, "linernotes", "fetch",
      "--artist=The Paper Lanterns",
    ])
}

@Test func rejectsInvalidFetchCommands() {
  #expect(
    LinernotesActionCommands.fetchCommand(
      settings: Sample.settings, artist: "   ", albums: [], mbid: nil)
      == .failure(.blankField("artist")))
  #expect(
    LinernotesActionCommands.fetchCommand(
      settings: Sample.settings, artist: "Band\0Name", albums: [], mbid: nil)
      == .failure(.containsNUL("artist")))
  #expect(
    LinernotesActionCommands.fetchCommand(
      settings: Sample.settings, artist: "Band", albums: ["Bad\0Album"], mbid: nil)
      == .failure(.containsNUL("album")))
  #expect(
    LinernotesActionCommands.fetchCommand(
      settings: Sample.settings, artist: "Band", albums: [], mbid: "bad\0mbid")
      == .failure(.containsNUL("mbid")))
  #expect(
    LinernotesActionCommands.fetchCommand(
      settings: Sample.settings, artist: "Band", albums: [], mbid: "not-a-uuid")
      == .failure(.invalidMBID))
}

@Test func buildsListCommands() throws {
  let defaultList = try LinernotesActionCommands.listCommand(
    settings: Sample.settings, kind: .all, state: .all, query: "  ", limit: 0
  ).get()
  #expect(
    defaultList.arguments == [
      Sample.settings.listensmith, "linernotes", "list",
      "--kind=all", "--state=all", "--json",
    ])

  let filteredList = try LinernotesActionCommands.listCommand(
    settings: Sample.settings, kind: .albums, state: .noMatch, query: " Harbor ", limit: 25
  ).get()
  #expect(
    filteredList.arguments == [
      Sample.settings.listensmith, "linernotes", "list",
      "--kind=albums", "--state=no_match", "--query=Harbor", "--limit=25", "--json",
    ])

  #expect(
    LinernotesActionCommands.listCommand(
      settings: Sample.settings, kind: .all, state: .all, query: "bad\0query", limit: 0)
      == .failure(.containsNUL("query")))

  for kind in LinernotesBrowseKind.allCases {
    #expect(!kind.displayName.isEmpty)
    #expect(kind.id == kind.rawValue)
  }
  for state in LinernotesBrowseState.allCases {
    #expect(!state.displayName.isEmpty)
    #expect(state.id == state.rawValue)
  }
}

@Test func buildsShowCommands() throws {
  let artistShow = try LinernotesActionCommands.showCommand(
    settings: Sample.settings, artist: "The Paper Lanterns", album: nil, title: nil
  ).get()
  #expect(
    artistShow.arguments == [
      Sample.settings.listensmith, "linernotes", "show",
      "--artist=The Paper Lanterns", "--json",
    ])

  let blankAlbumShow = try LinernotesActionCommands.showCommand(
    settings: Sample.settings, artist: "The Paper Lanterns", album: "   ", title: nil
  ).get()
  #expect(
    blankAlbumShow.arguments == [
      Sample.settings.listensmith, "linernotes", "show",
      "--artist=The Paper Lanterns", "--json",
    ])

  let albumShow = try LinernotesActionCommands.showCommand(
    settings: Sample.settings, artist: "The Paper Lanterns", album: "Harbor Lights", title: "  "
  ).get()
  #expect(
    albumShow.arguments == [
      Sample.settings.listensmith, "linernotes", "show",
      "--artist=The Paper Lanterns", "--album=Harbor Lights", "--json",
    ])

  let songShow = try LinernotesActionCommands.showCommand(
    settings: Sample.settings, artist: "The Paper Lanterns", album: "Harbor Lights",
    title: "Low Water"
  ).get()
  #expect(
    songShow.arguments == [
      Sample.settings.listensmith, "linernotes", "show",
      "--artist=The Paper Lanterns", "--album=Harbor Lights", "--title=Low Water", "--json",
    ])

  #expect(
    LinernotesActionCommands.showCommand(
      settings: Sample.settings, artist: "Bad\0Artist", album: nil, title: nil)
      == .failure(.containsNUL("artist")))
  #expect(
    LinernotesActionCommands.showCommand(
      settings: Sample.settings, artist: "Band", album: "Bad\0Album", title: nil)
      == .failure(.containsNUL("album")))
  #expect(
    LinernotesActionCommands.showCommand(
      settings: Sample.settings, artist: "Band", album: nil, title: "Bad\0Title")
      == .failure(.containsNUL("title")))
}

@Test func decodesListAndShowSnapshots() throws {
  let list = try LinernotesListSnapshot.decode(sampleListJSON)
  #expect(list.format == 1)
  #expect(!list.isEmpty)
  #expect(list.totalCount == 4)
  #expect(list.artists[0].id == "artist:The Paper Lanterns")
  #expect(list.artists[0].hasSummary)
  #expect(list.artists[0].hasPhoto)
  #expect(list.albums[0].id == "album:The Paper Lanterns\u{1F}Harbor Lights")
  #expect(list.albums[0].overridden)
  #expect(list.songs[0].id == "song:The Paper Lanterns\u{1F}Low Water\u{1F}Harbor Lights")
  #expect(list.songs[1].id == "song:The Paper Lanterns\u{1F}Single Cut\u{1F}")

  let emptyList = try LinernotesListSnapshot.decode(
    Data(#"{"format": 1, "artists": [], "albums": [], "songs": []}"#.utf8))
  #expect(emptyList.isEmpty)
  #expect(emptyList.totalCount == 0)

  let artistShow = try LinernotesShowSnapshot.decode(sampleArtistShowJSON)
  #expect(artistShow.kind == "artist")
  #expect(artistShow.credit?.license == "CC BY-SA 4.0")
  #expect(artistShow.credit?.sourceURL == "https://example.org/wiki/File:Band.jpg")
  #expect(artistShow.safePageURL?.absoluteString == "https://example.org/wiki/The_Paper_Lanterns")

  let albumShow = try LinernotesShowSnapshot.decode(sampleAlbumShowJSON)
  #expect(albumShow.kind == "album")
  #expect(albumShow.year == 2021)
  #expect(albumShow.tracks == ["Low Water", "Foghorn"])

  let songShow = try LinernotesShowSnapshot.decode(sampleSongShowJSON)
  #expect(songShow.kind == "song")
  #expect(songShow.writers == ["Alex Rivera"])
  #expect(songShow.producers == ["Sam Chen"])
  #expect(songShow.featuring == ["Guest Vocalist"])
  #expect(songShow.safePageURL == nil)

  let noPageShow = try LinernotesShowSnapshot.decode(
    Data(#"{"format": 1, "kind": "artist", "artist": "Band", "state": "pending"}"#.utf8))
  #expect(noPageShow.safePageURL == nil)

  let emptyHostShow = try LinernotesShowSnapshot.decode(
    Data(
      #"{"format": 1, "kind": "artist", "artist": "Band", "state": "sure", "page_url": "http://"}"#
        .utf8))
  #expect(emptyHostShow.safePageURL == nil)

  let schemeOnlyShow = try LinernotesShowSnapshot.decode(
    Data(
      #"{"format": 1, "kind": "artist", "artist": "Band", "state": "sure", "page_url": "https:"}"#
        .utf8))
  #expect(schemeOnlyShow.safePageURL == nil)
}

@Test func rejectsBadListOrShowJSONAndDescribesErrors() {
  #expect(throws: LinernotesActionError.malformed) {
    _ = try LinernotesListSnapshot.decode(Data("not json".utf8))
  }
  #expect(throws: LinernotesActionError.unsupportedFormat(2)) {
    _ = try LinernotesListSnapshot.decode(
      Data(#"{"format": 2, "artists": [], "albums": [], "songs": []}"#.utf8))
  }
  #expect(throws: LinernotesActionError.malformed) {
    _ = try LinernotesShowSnapshot.decode(Data("{".utf8))
  }
  #expect(throws: LinernotesActionError.unsupportedFormat(9)) {
    _ = try LinernotesShowSnapshot.decode(
      Data(#"{"format": 9, "kind": "artist", "artist": "Band", "state": "sure"}"#.utf8))
  }

  #expect(LinernotesActionError.blankField("artist").description.contains("blank"))
  #expect(LinernotesActionError.containsNUL("artist").description.contains("NUL"))
  #expect(LinernotesActionError.invalidMBID.description.contains("UUID"))
  #expect(LinernotesActionError.malformed.description.contains("JSON"))
  #expect(LinernotesActionError.unsupportedFormat(2).description.contains("2"))
}
