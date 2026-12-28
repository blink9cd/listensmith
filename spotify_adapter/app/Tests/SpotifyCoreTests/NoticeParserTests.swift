import Foundation
import Testing

@testable import SpotifyCore

@Test func parsesValidMusicNoticeAndNormalizesDurationToSeconds() throws {
  let userInfo: [AnyHashable: Any] = [
    "Name": "Paper Comet",
    "Artist": "Velvet Marsh",
    "Album": "Tin Harbor",
    "Album Artist": "Marsh Collective",
    "Track ID": "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    "Duration": 214_500,
    "Playback Position": 42.25,
    "Player State": "Playing",
    "Track Number": 3,
    "Disc Number": 1,
    "Has Artwork": true,
  ]

  let snapshot = try NoticeParser.parse(userInfo).get()
  #expect(snapshot.kind == .track)
  #expect(snapshot.trackId == "spotify:track:4uLU6hMCjMI75M1A2tKUQC")
  #expect(snapshot.title == "Paper Comet")
  #expect(snapshot.artist == "Velvet Marsh")
  #expect(snapshot.album == "Tin Harbor")
  #expect(snapshot.albumArtist == "Marsh Collective")
  #expect(snapshot.durationSeconds == 214.5)
  #expect(snapshot.positionSeconds == 42.25)
  #expect(snapshot.state == .playing)
  #expect(snapshot.artworkUrl == nil)
  #expect(snapshot.spotifyUrl == nil)
  #expect(snapshot.trackNumber == 3)
  #expect(snapshot.discNumber == 1)
}

@Test func parsesPausedAndStoppedStates() throws {
  let pausedInfo: [AnyHashable: Any] = [
    "Name": "Paper Comet",
    "Artist": "Velvet Marsh",
    "Track ID": "spotify:track:abc123",
    "Duration": 180_000.0,
    "Playback Position": 10.0,
    "Player State": "Paused",
  ]
  let paused = try NoticeParser.parse(pausedInfo).get()
  #expect(paused.state == .paused)
  #expect(paused.durationSeconds == 180.0)

  let bareStopped = try NoticeParser.parse(["Player State": "Stopped"]).get()
  #expect(bareStopped.state == .stopped)
  #expect(bareStopped.trackId.isEmpty)
}

@Test func detectsAdsBeforeEmptyFieldChecks() throws {
  let adInfo: [AnyHashable: Any] = [
    "Name": "",
    "Artist": "",
    "Track ID": "spotify:ad:0123456789abcdef",
    "Duration": 30_000,
    "Playback Position": 5.0,
    "Player State": "Playing",
  ]

  let snapshot = try NoticeParser.parse(adInfo).get()
  #expect(snapshot.kind == .advertisement)
  #expect(snapshot.trackId == "spotify:ad:0123456789abcdef")
  #expect(snapshot.state == .playing)
}

@Test func dropsNoticeWithMissingOrUnknownPlayerState() {
  let missingState: [AnyHashable: Any] = [
    "Name": "Paper Comet",
    "Artist": "Velvet Marsh",
    "Track ID": "spotify:track:abc123",
  ]
  #expect(NoticeParser.parse(missingState) == .failure(.missingPlayerState))

  let unknownState: [AnyHashable: Any] = [
    "Name": "Paper Comet",
    "Artist": "Velvet Marsh",
    "Track ID": "spotify:track:abc123",
    "Player State": "Buffering",
  ]
  #expect(NoticeParser.parse(unknownState) == .failure(.unknownPlayerState))
}

@Test func parsesPodcastEpisodeWithBlankArtistUsingAlbumFallback() throws {
  let episodeInfo: [AnyHashable: Any] = [
    "Name": "Episode 42: Harbor Signals",
    "Artist": "",
    "Album": "Signal Cast",
    "Track ID": "spotify:episode:512ojhOuo1ktJprKbVcKyQ",
    "Duration": 1_800_000,
    "Playback Position": 120.5,
    "Player State": "Playing",
  ]

  let snapshot = try NoticeParser.parse(episodeInfo).get()
  #expect(snapshot.kind == .episode)
  #expect(snapshot.title == "Episode 42: Harbor Signals")
  #expect(snapshot.artist == "Signal Cast")
  #expect(snapshot.album == "Signal Cast")
}

@Test func dropsPodcastEpisodeWhenBothArtistAndAlbumAreEmpty() {
  let episodeInfo: [AnyHashable: Any] = [
    "Name": "Episode 42: Harbor Signals",
    "Artist": "",
    "Album": "",
    "Track ID": "spotify:episode:512ojhOuo1ktJprKbVcKyQ",
    "Player State": "Playing",
  ]
  #expect(NoticeParser.parse(episodeInfo) == .failure(.emptyArtist))

  let missingTitle: [AnyHashable: Any] = [
    "Name": "",
    "Artist": "",
    "Album": "Signal Cast",
    "Track ID": "spotify:episode:512ojhOuo1ktJprKbVcKyQ",
    "Player State": "Playing",
  ]
  #expect(NoticeParser.parse(missingTitle) == .failure(.emptyTitle))
}

@Test func parsesLocalFileTrackAndDropsWhenTitleOrArtistMissing() throws {
  let localInfo: [AnyHashable: Any] = [
    "Name": "Demo Tape",
    "Artist": "Garage Band",
    "Album": "Rehearsal",
    "Track ID": "spotify:local:Garage+Band:Rehearsal:Demo+Tape:185",
    "Duration": 185_000,
    "Playback Position": 0.0,
    "Player State": "Playing",
  ]

  let snapshot = try NoticeParser.parse(localInfo).get()
  #expect(snapshot.kind == .local)
  #expect(snapshot.title == "Demo Tape")
  #expect(snapshot.artist == "Garage Band")

  let noArtist: [AnyHashable: Any] = [
    "Name": "Demo Tape",
    "Artist": "",
    "Album": "Rehearsal",
    "Track ID": "spotify:local:Garage+Band:Rehearsal:Demo+Tape:185",
    "Player State": "Playing",
  ]
  #expect(NoticeParser.parse(noArtist) == .failure(.emptyArtist))

  let noTitle: [AnyHashable: Any] = [
    "Name": "",
    "Artist": "Garage Band",
    "Track ID": "spotify:track:abc123",
    "Player State": "Playing",
  ]
  #expect(NoticeParser.parse(noTitle) == .failure(.emptyTitle))
}

@Test func dropsPlayingNoticeWithMissingTrackId() {
  let missingId: [AnyHashable: Any] = [
    "Name": "Paper Comet",
    "Artist": "Velvet Marsh",
    "Player State": "Playing",
  ]
  #expect(NoticeParser.parse(missingId) == .failure(.missingTrackId))
}

@Test func ignoresNegativeOrInvalidNumericNoticeFields() throws {
  let userInfo: [AnyHashable: Any] = [
    "Name": "Paper Comet",
    "Artist": "Velvet Marsh",
    "Track ID": "spotify:track:abc123",
    "Duration": -100,
    "Playback Position": -5.0,
    "Track Number": true,
    "Disc Number": "not-an-int",
    "Player State": "Playing",
  ]

  let snapshot = try NoticeParser.parse(userInfo).get()
  #expect(snapshot.durationSeconds == nil)
  #expect(snapshot.positionSeconds == nil)
  #expect(snapshot.trackNumber == nil)
  #expect(snapshot.discNumber == nil)
}
