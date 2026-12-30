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

@Test func formatsReviewReasonsAndBuildsMusicBrainzURLs() {
  #expect(!LinernotesReviewDisplay.queueExplanation.isEmpty)
  #expect(
    LinernotesReviewDisplay.formatReason("0 candidates, 0 matched an album", candidateCount: 0)
      == "no matches found")
  #expect(
    LinernotesReviewDisplay.formatReason("1 candidates, 0 matched an album", candidateCount: 1)
      == "1 possible match · couldn't confirm by album")
  #expect(
    LinernotesReviewDisplay.formatReason("1 candidate, 0 matched an album", candidateCount: 1)
      == "1 possible match · couldn't confirm by album")
  #expect(
    LinernotesReviewDisplay.formatReason("3 candidates, 0 matched an album", candidateCount: 3)
      == "3 possible matches · couldn't confirm by album")
  #expect(
    LinernotesReviewDisplay.formatReason("2 candidates, 2 matched an album", candidateCount: 2)
      == "2 possible matches · 2 matched an album")
  #expect(LinernotesReviewDisplay.formatReason("", candidateCount: 0) == "no matches found")
  #expect(LinernotesReviewDisplay.formatReason("", candidateCount: 1) == "1 possible match")
  #expect(LinernotesReviewDisplay.formatReason("", candidateCount: 4) == "4 possible matches")
  #expect(
    LinernotesReviewDisplay.formatReason("1 candidates match", candidateCount: 1)
      == "1 candidate match")
  #expect(
    LinernotesReviewDisplay.formatReason("2 release groups match", candidateCount: 2)
      == "2 release groups match")
  #expect(
    LinernotesReviewDisplay.formatReason("bad, x matched an album", candidateCount: 1)
      == "bad, x matched an album")
  #expect(
    LinernotesReviewDisplay.formatReason("x candidates, 0 matched an album", candidateCount: 1)
      == "x candidates, 0 matched an album")

  let mbid = "00000000-0000-4000-8000-000000000001"
  #expect(
    LinernotesReviewDisplay.musicBrainzURL(kind: .artist, mbid: mbid)?.absoluteString
      == "https://musicbrainz.org/artist/\(mbid)")
  #expect(
    LinernotesReviewDisplay.musicBrainzURL(kind: .releaseGroup, mbid: mbid)?.absoluteString
      == "https://musicbrainz.org/release-group/\(mbid)")
  #expect(
    LinernotesReviewDisplay.musicBrainzURL(kind: .recording, mbid: mbid)?.absoluteString
      == "https://musicbrainz.org/recording/\(mbid)")
  #expect(LinernotesReviewDisplay.musicBrainzURL(kind: .artist, mbid: "   ") == nil)
  #expect(LinernotesReviewDisplay.musicBrainzURL(kind: .artist, mbid: "../bad") == nil)
}

@Test func filtersReviewSnapshotAcrossAllCategories() throws {
  let snapshot = try LinernotesReviewSnapshot.decode(sampleReviewJSON)
  #expect(snapshot.filtered(by: "   ") == snapshot)
  #expect(snapshot.filtered(by: "no-such-match").isEmpty)
  #expect(snapshot.filtered(by: "us indie").artists.count == 1)
  #expect(snapshot.filtered(by: "2 candidates").artists.count == 1)
  #expect(snapshot.filtered(by: "catalog-1700000001").covers.count == 1)
  #expect(snapshot.filtered(by: "no cover found").covers.count == 1)
  #expect(snapshot.filtered(by: "2021").albums.count == 1)
  #expect(snapshot.filtered(by: "2 release groups").albums.count == 1)
  #expect(snapshot.filtered(by: "low water").songs.count == 1)
  #expect(snapshot.filtered(by: "3:12").songs.count == 1)
  #expect(snapshot.filtered(by: "2 recordings").songs.count == 1)

  let nilFields = try LinernotesReviewSnapshot.decode(
    Data(
      """
      {
        "format": 1,
        "artists": [],
        "covers": [{"key": "album-0123456789abcdef", "reason": "missing"}],
        "albums": [],
        "songs": [{"key": "song-1", "artist": "Band", "title": "Track", "reason": "tied", "candidates": []}]
      }
      """.utf8))
  #expect(nilFields.filtered(by: "missing").covers.count == 1)
  #expect(nilFields.filtered(by: "tied").songs.count == 1)
  #expect(nilFields.filtered(by: "nope").isEmpty)
}
