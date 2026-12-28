import Foundation
import Testing

import enum MenubarKitCore.CommandOutcome

@testable import MonitorCore

private let sampleReviewJSON = Data(
  """
  {
    "format": 1,
    "artists": [{
      "key": "the paper lanterns", "name": "The Paper Lanterns",
      "reason": "2 candidates match",
      "candidates": [{
        "mbid": "00000000-0000-4000-8000-000000000001", "name": "The Paper Lanterns",
        "disambiguation": "US indie", "matched_albums": ["Harbor Lights"]
      }]
    }],
    "covers": [{
      "key": "catalog-1700000001", "artist": "The Paper Lanterns",
      "album": "Harbor Lights", "reason": "no cover found"
    }],
    "albums": [{
      "key": "album-0123456789abcdef", "artist": "The Paper Lanterns",
      "album": "Harbor Lights", "reason": "2 release groups match",
      "candidates": [
        {"mbid": "00000000-0000-4000-8000-000000000002", "label": "Harbor Lights (2021)"}
      ]
    }],
    "songs": [{
      "key": "song-0123456789abcdef", "artist": "The Paper Lanterns",
      "title": "Low Water", "album": "Harbor Lights", "reason": "2 recordings match",
      "candidates": [
        {"mbid": "00000000-0000-4000-8000-000000000011", "label": "Low Water (3:12)"}
      ]
    }]
  }
  """.utf8)

@Test func decodesLinernotesReviewSnapshot() throws {
  let snapshot = try LinernotesReviewSnapshot.decode(sampleReviewJSON)
  #expect(snapshot.format == 1)
  #expect(snapshot.artists[0].id == "the paper lanterns")
  #expect(snapshot.artists[0].candidates[0].id == "00000000-0000-4000-8000-000000000001")
  #expect(snapshot.artists[0].candidates[0].matchedAlbums == ["Harbor Lights"])
  #expect(snapshot.covers[0].id == "catalog-1700000001")
  #expect(snapshot.albums[0].id == "album-0123456789abcdef")
  #expect(snapshot.albums[0].candidates[0].id == "00000000-0000-4000-8000-000000000002")
  #expect(snapshot.songs[0].id == "song-0123456789abcdef")
  #expect(!snapshot.isEmpty)

  let empty = try LinernotesReviewSnapshot.decode(
    Data(#"{"format": 1, "artists": [], "covers": [], "albums": [], "songs": []}"#.utf8))
  #expect(empty.isEmpty)
}

@Test func rejectsBadReviewSnapshotFormatOrJSON() {
  #expect(throws: LinernotesReviewError.malformed) {
    _ = try LinernotesReviewSnapshot.decode(Data("not json".utf8))
  }
  let badFormat = Data(
    #"{"format": 2, "artists": [], "covers": [], "albums": [], "songs": []}"#.utf8)
  #expect(throws: LinernotesReviewError.unsupportedFormat(2)) {
    _ = try LinernotesReviewSnapshot.decode(badFormat)
  }
}

@Test func buildsArtistAndCoverOverrideCommands() throws {
  let reviewCmd = Sample.settings.linernotesReviewCommand()
  #expect(reviewCmd.executable == Sample.settings.python)
  #expect(reviewCmd.arguments == [Sample.settings.listensmith, "linernotes", "review", "--json"])

  let mbid = "00000000-0000-4000-8000-000000000001"
  let artistCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .artistMBID(artist: "--The Paper Lanterns", mbid: mbid.uppercased())
  ).get()
  #expect(
    artistCmd.arguments == [
      Sample.settings.listensmith, "linernotes", "override",
      "--artist=--The Paper Lanterns", "--mbid=\(mbid)",
    ])

  let noMatchCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings, action: .artistNoMatch(artist: "The Paper Lanterns")
  ).get()
  #expect(noMatchCmd.arguments.contains("--no-match"))

  let photoCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .artistPhoto(
      artist: "-Band", filePath: "/opt/sample/photo.jpg", credit: "--Sample Credit")
  ).get()
  #expect(
    photoCmd.arguments == [
      Sample.settings.listensmith, "linernotes", "override",
      "--artist=-Band", "--photo=/opt/sample/photo.jpg", "--photo-credit=--Sample Credit",
    ])

  let photoNoCredit = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .artistPhoto(
      artist: "The Paper Lanterns", filePath: "/opt/sample/photo.jpg", credit: nil)
  ).get()
  #expect(!photoNoCredit.arguments.contains("--photo-credit"))

  let summaryCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .artistSummaryFile(artist: "The Paper Lanterns", filePath: "/opt/sample/note.txt")
  ).get()
  #expect(summaryCmd.arguments.contains("--summary-file=/opt/sample/note.txt"))
}

@Test func buildsCoverOverrideCommands() throws {
  let coverCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .coverImage(coverKey: "catalog-1700000001", filePath: "/opt/sample/cover.png")
  ).get()
  #expect(
    coverCmd.arguments == [
      Sample.settings.listensmith, "linernotes", "override",
      "--cover-key=catalog-1700000001", "--image=/opt/sample/cover.png",
    ])

  let albumCoverCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .coverImage(coverKey: "album-0123456789abcdef", filePath: "/opt/sample/cover.png")
  ).get()
  #expect(albumCoverCmd.arguments.contains("--cover-key=album-0123456789abcdef"))
}

@Test func buildsAlbumAndSongOverrideCommands() throws {
  let mbid = "00000000-0000-4000-8000-000000000001"
  let albumMbidCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .albumMBID(artist: "The Paper Lanterns", album: "Harbor Lights", mbid: mbid)
  ).get()
  #expect(albumMbidCmd.arguments.contains("--mbid=\(mbid)"))

  let albumCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .albumNoMatch(artist: "The Paper Lanterns", album: "Harbor Lights")
  ).get()
  #expect(albumCmd.arguments.contains("--album=Harbor Lights"))

  let albumSummaryCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .albumSummaryFile(
      artist: "The Paper Lanterns", album: "Harbor Lights", filePath: "/opt/sample/album.txt")
  ).get()
  #expect(albumSummaryCmd.arguments.contains("--summary-file=/opt/sample/album.txt"))

  let songMbidCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .songMBID(artist: "The Paper Lanterns", title: "Low Water", album: nil, mbid: mbid)
  ).get()
  #expect(songMbidCmd.arguments.contains("--mbid=\(mbid)"))

  let songNoMatchCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .songNoMatch(artist: "The Paper Lanterns", title: "Low Water", album: nil)
  ).get()
  #expect(songNoMatchCmd.arguments.contains("--no-match"))

  let songCmd = try LinernotesOverrideCommands.command(
    settings: Sample.settings,
    action: .songSummaryFile(
      artist: "-The Paper Lanterns", title: "--Low Water", album: "-Harbor Lights",
      filePath: "/opt/sample/note.txt")
  ).get()
  #expect(
    songCmd.arguments == [
      Sample.settings.listensmith, "linernotes", "override",
      "--artist=-The Paper Lanterns", "--title=--Low Water", "--album=-Harbor Lights",
      "--summary-file=/opt/sample/note.txt",
    ])
}

@Test func refusesInvalidLinernotesOverridesAndDescribesErrors() {
  let mbid = "00000000-0000-4000-8000-000000000001"
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings, action: .artistMBID(artist: "   ", mbid: mbid))
      == .failure(.blankField("artist")))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings, action: .albumNoMatch(artist: "Band", album: " "))
      == .failure(.blankField("album")))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings, action: .songNoMatch(artist: "Band", title: " ", album: nil))
      == .failure(.blankField("title")))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings, action: .artistMBID(artist: "Band", mbid: "not-a-uuid"))
      == .failure(.invalidMBID))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings,
      action: .coverImage(coverKey: "catalog-abc", filePath: "/opt/sample/cover.png"))
      == .failure(.invalidCoverKey))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings,
      action: .coverImage(coverKey: "album-short", filePath: "/opt/sample/cover.png"))
      == .failure(.invalidCoverKey))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings,
      action: .coverImage(coverKey: "bad-key", filePath: "/opt/sample/cover.png"))
      == .failure(.invalidCoverKey))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings,
      action: .coverImage(coverKey: "album-0123456789abcdef", filePath: "relative.png"))
      == .failure(.relativeFilePath))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings,
      action: .artistSummaryFile(artist: "Band", filePath: "relative.txt"))
      == .failure(.relativeFilePath))
}

@Test func refusesNULBytesAndDescribesLinernotesErrors() {
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings, action: .artistNoMatch(artist: "Band\0Name"))
      == .failure(.containsNUL("artist")))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings,
      action: .songNoMatch(artist: "Band", title: "Song", album: "Alb\0um"))
      == .failure(.containsNUL("album")))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings,
      action: .artistPhoto(artist: "Band", filePath: "/opt/a.jpg", credit: "Bad\0Credit"))
      == .failure(.containsNUL("photo_credit")))
  #expect(
    LinernotesOverrideCommands.command(
      settings: Sample.settings,
      action: .artistSummaryFile(artist: "Band", filePath: "/opt/a\0.txt"))
      == .failure(.containsNUL("file path")))
  #expect(LinernotesOverrideError.blankField("artist").description.contains("blank"))
  #expect(LinernotesOverrideError.containsNUL("artist").description.contains("NUL"))
  #expect(LinernotesOverrideError.invalidMBID.description.contains("UUID"))
  #expect(LinernotesOverrideError.invalidCoverKey.description.contains("catalog-"))
  #expect(LinernotesOverrideError.relativeFilePath.description.contains("absolute"))
}

@Test func formatsLinernotesCommandOutcomes() {
  let saved = LinernotesCommandParser.message(
    for: .exited(code: 0, output: Data("override saved: Band: mbid\n".utf8), errorTail: ""))
  #expect(saved == .succeeded("override saved: Band: mbid"))
  #expect(
    LinernotesCommandParser.message(for: .exited(code: 0, output: Data([0xFF]), errorTail: ""))
      == .succeeded("Saved"))

  let refused = LinernotesCommandParser.message(
    for: .exited(code: 1, output: Data(), errorTail: "ERROR: bad mbid\n"))
  #expect(refused == .error("ERROR: bad mbid"))
  #expect(
    LinernotesCommandParser.message(for: .exited(code: 2, output: Data(), errorTail: ""))
      == .error("Command failed (exit 2)"))

  #expect(LinernotesCommandParser.message(for: .timedOut) == .error("Command timed out"))
  #expect(
    LinernotesCommandParser.message(for: .couldNotStart("missing"))
      == .error("Could not start: missing"))
}
