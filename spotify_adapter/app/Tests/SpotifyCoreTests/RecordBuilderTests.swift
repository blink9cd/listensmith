import Foundation
import Testing

@testable import SpotifyCore

private let samplePlayId = "12345678-1234-4123-8123-123456789ABC"
private let expectedLowerPlayId = "12345678-1234-4123-8123-123456789abc"
private let sampleTimestamp = 1_735_000_000.9

private func sampleTrackSnapshot(
  kind: TrackKind = .track,
  trackId: String = "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
  title: String = "Paper Comet",
  artist: String = "Velvet Marsh",
  album: String? = "Tin Harbor",
  albumArtist: String? = "Marsh Collective",
  durationSeconds: Double? = 214.6,
  positionSeconds: Double? = 42.5,
  state: PlayerState = .playing,
  artworkUrl: String? = "https://i.scdn.co/image/cover-art-example",
  spotifyUrl: String? = "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
  trackNumber: Int? = 4,
  discNumber: Int? = 1
) -> TrackSnapshot {
  TrackSnapshot(
    kind: kind,
    trackId: trackId,
    title: title,
    artist: artist,
    album: album,
    albumArtist: albumArtist,
    durationSeconds: durationSeconds,
    positionSeconds: positionSeconds,
    state: state,
    artworkUrl: artworkUrl,
    spotifyUrl: spotifyUrl,
    trackNumber: trackNumber,
    discNumber: discNumber
  )
}

@Test func buildsSingleRecordForSpotifyCatalogTrack() throws {
  let play = ClosedPlay(
    snapshot: sampleTrackSnapshot(),
    playId: samplePlayId,
    piece: 2,
    startedAt: sampleTimestamp,
    heardSeconds: 95.8
  )

  let record = RecordBuilder.single(play, version: "0.1.0")
  #expect(record["listen_type"] as? String == "single")

  let payload = try #require(record["payload"] as? [[String: Any]])
  #expect(payload.count == 1)
  #expect(payload[0]["listened_at"] as? Int == 1_735_000_000)

  let metadata = try #require(payload[0]["track_metadata"] as? [String: Any])
  #expect(metadata["artist_name"] as? String == "Velvet Marsh")
  #expect(metadata["track_name"] as? String == "Paper Comet")
  #expect(metadata["release_name"] as? String == "Tin Harbor")

  let info = try #require(metadata["additional_info"] as? [String: Any])
  #expect(info["submission_client"] as? String == "listensmith-spotify")
  #expect(info["submission_client_version"] as? String == "0.1.0")
  #expect(info["media_player"] as? String == "Spotify")
  #expect(info["music_service"] as? String == "spotify.com")
  #expect(info["music_service_name"] as? String == "Spotify")
  #expect(info["ls_media_type"] as? String == "music")
  #expect(info["ls_source"] as? String == "catalog")
  #expect(info["ls_catalog_provider"] as? String == "spotify")
  #expect(info["ls_catalog_id"] as? String == "spotify:track:4uLU6hMCjMI75M1A2tKUQC")
  #expect(info["spotify_id"] as? String == "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC")
  #expect(info["origin_url"] as? String == "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC")
  #expect(
    info["ls_artwork_url"] as? String == "https://i.scdn.co/image/cover-art-example")
  #expect(info["ls_play_id"] as? String == expectedLowerPlayId)
  #expect(info["ls_piece"] as? Int == 2)
  #expect(info["duration_played"] as? Int == 95)
  #expect(info["duration"] as? Int == 215)
  #expect(info["tracknumber"] as? String == "4")
  #expect(info["ls_disc_number"] as? Int == 1)
  #expect(info["ls_album_artist"] as? String == "Marsh Collective")

  // Ensure JSONSerialization produces valid UTF-8 JSON.
  let data = try RecordBuilder.jsonData(record)
  #expect(!data.isEmpty)
}

@Test func buildsPodcastEpisodeRecordWithPodcastMediaTypeAndOriginUrl() throws {
  let snapshot = sampleTrackSnapshot(
    kind: .episode,
    trackId: "spotify:episode:512ojhOuo1ktJprKbVcKyQ",
    title: "Episode 42",
    artist: "Signal Cast",
    album: "Signal Cast",
    albumArtist: "Signal Cast",
    spotifyUrl: nil
  )
  let play = ClosedPlay(
    snapshot: snapshot,
    playId: samplePlayId,
    piece: 1,
    startedAt: sampleTimestamp,
    heardSeconds: 600.0
  )

  let record = RecordBuilder.single(play, version: "0.1.0")
  let payload = try #require(record["payload"] as? [[String: Any]])
  let metadata = try #require(payload[0]["track_metadata"] as? [String: Any])
  let info = try #require(metadata["additional_info"] as? [String: Any])

  #expect(info["ls_media_type"] as? String == "podcast")
  #expect(info["ls_source"] as? String == "catalog")
  #expect(info["ls_catalog_provider"] as? String == "spotify")
  #expect(info["ls_catalog_id"] as? String == "spotify:episode:512ojhOuo1ktJprKbVcKyQ")
  #expect(
    info["origin_url"] as? String == "https://open.spotify.com/episode/512ojhOuo1ktJprKbVcKyQ")
  #expect(info["spotify_id"] == nil)
  // albumArtist matching artist is omitted.
  #expect(info["ls_album_artist"] == nil)
}

@Test func omitsCatalogAndSpotifyIdFieldsForLocalFiles() throws {
  let snapshot = sampleTrackSnapshot(
    kind: .local,
    trackId: "spotify:local:Artist:Album:Song:200",
    title: "Song",
    artist: "Artist",
    album: "Album",
    artworkUrl: nil,
    spotifyUrl: nil
  )
  let play = ClosedPlay(
    snapshot: snapshot,
    playId: samplePlayId,
    piece: 1,
    startedAt: sampleTimestamp,
    heardSeconds: 45.0
  )

  let record = RecordBuilder.single(play, version: "0.1.0")
  let payload = try #require(record["payload"] as? [[String: Any]])
  let metadata = try #require(payload[0]["track_metadata"] as? [String: Any])
  let info = try #require(metadata["additional_info"] as? [String: Any])

  #expect(info["ls_media_type"] as? String == "music")
  #expect(info["ls_source"] == nil)
  #expect(info["ls_catalog_provider"] == nil)
  #expect(info["ls_catalog_id"] == nil)
  #expect(info["spotify_id"] == nil)
  #expect(info["origin_url"] == nil)
  #expect(info["ls_artwork_url"] == nil)
}

@Test func filtersInvalidArtworkUrlsAndNonPositiveDurations() throws {
  let invalidUrls: [String?] = [
    nil,
    "",
    "http://i.scdn.co/image/insecure",
    "https://a",
    "https://i.scdn.co/image/has space",
    "https://i.scdn.co/" + String(repeating: "a", count: 2040),
  ]

  for url in invalidUrls {
    let snapshot = sampleTrackSnapshot(durationSeconds: 0.0, artworkUrl: url, spotifyUrl: nil)
    let play = ClosedPlay(
      snapshot: snapshot,
      playId: samplePlayId,
      piece: 1,
      startedAt: sampleTimestamp,
      heardSeconds: 10.0
    )
    let record = RecordBuilder.single(play, version: "0.1.0")
    let payload = try #require(record["payload"] as? [[String: Any]])
    let metadata = try #require(payload[0]["track_metadata"] as? [String: Any])
    let info = try #require(metadata["additional_info"] as? [String: Any])
    #expect(info["ls_artwork_url"] == nil)
    #expect(info["duration"] == nil)
    // Derives open.spotify.com URL from trackId when spotifyUrl is nil.
    #expect(
      info["spotify_id"] as? String == "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC")
  }
}

@Test func buildsPlayingNowRecordWithRequiredLiveFields() throws {
  let event = NowPlayingEvent(
    snapshot: sampleTrackSnapshot(artworkUrl: nil),
    playId: samplePlayId,
    state: .paused,
    positionSeconds: 97.25,
    measuredAt: 1_735_000_123.5
  )

  let record = RecordBuilder.playingNow(event, version: "0.1.0")
  #expect(record["listen_type"] as? String == "playing_now")

  let payload = try #require(record["payload"] as? [[String: Any]])
  #expect(payload.count == 1)
  #expect(payload[0]["listened_at"] == nil)

  let metadata = try #require(payload[0]["track_metadata"] as? [String: Any])
  let info = try #require(metadata["additional_info"] as? [String: Any])
  #expect(info["submission_client"] as? String == "listensmith-spotify")
  #expect(info["submission_client_version"] as? String == "0.1.0")
  #expect(info["ls_play_id"] as? String == expectedLowerPlayId)
  #expect(info["ls_state"] as? String == "paused")
  #expect(info["ls_position_seconds"] as? Double == 97.25)
  #expect(info["ls_measured_at"] as? Double == 1_735_000_123.5)
  #expect(info["duration"] as? Int == 215)
  #expect(info["ls_artwork_url"] == nil)
  #expect(info["ls_piece"] == nil)
  #expect(info["duration_played"] == nil)
}

@Test func clampsOutOfRangeNumericFieldsAndHandlesNilPlayId() throws {
  let play = ClosedPlay(
    snapshot: sampleTrackSnapshot(durationSeconds: 1e30, trackNumber: 0, discNumber: 1_000),
    playId: samplePlayId,
    piece: 1_500,
    startedAt: 100.0,
    heardSeconds: 9_999_999.0
  )
  let single = RecordBuilder.single(play, version: "0.1.0")
  let singlePayload = try #require(single["payload"] as? [[String: Any]])
  #expect(singlePayload[0]["listened_at"] as? Int == 1_033_430_400)
  let singleMeta = try #require(singlePayload[0]["track_metadata"] as? [String: Any])
  let singleInfo = try #require(singleMeta["additional_info"] as? [String: Any])
  #expect(singleInfo["ls_piece"] as? Int == 999)
  #expect(singleInfo["duration_played"] as? Int == 2_073_600)
  #expect(singleInfo["duration"] == nil)
  #expect(singleInfo["tracknumber"] == nil)
  #expect(singleInfo["ls_disc_number"] == nil)

  let stoppedEvent = NowPlayingEvent(
    snapshot: sampleTrackSnapshot(album: nil),
    playId: nil,
    state: .stopped,
    positionSeconds: -10.0,
    measuredAt: .nan
  )
  let now = RecordBuilder.playingNow(stoppedEvent, version: "0.1.0")
  let nowPayload = try #require(now["payload"] as? [[String: Any]])
  let nowMeta = try #require(nowPayload[0]["track_metadata"] as? [String: Any])
  #expect(nowMeta["release_name"] == nil)
  let nowInfo = try #require(nowMeta["additional_info"] as? [String: Any])
  #expect(nowInfo["ls_play_id"] == nil)
  #expect(nowInfo["ls_state"] as? String == "stopped")
  #expect(nowInfo["ls_position_seconds"] as? Double == 0.0)
  #expect(nowInfo["ls_measured_at"] as? Double == 1_033_430_400.0)
}

@Test func emitsOptionalDeviceFieldsWhenConfiguredAndOmitsWhenUnsetOrInvalid() throws {
  let play = ClosedPlay(
    snapshot: sampleTrackSnapshot(),
    playId: samplePlayId,
    piece: 1,
    startedAt: sampleTimestamp,
    heardSeconds: 60.0
  )
  let event = NowPlayingEvent(
    snapshot: sampleTrackSnapshot(),
    playId: samplePlayId,
    state: .playing,
    positionSeconds: 15.0,
    measuredAt: 1_735_000_015.0
  )

  let singleWithDevice = RecordBuilder.single(
    play, version: "0.1.0", device: "  Studio Mac  ", deviceType: "desktop"
  )
  let singlePayload = try #require(singleWithDevice["payload"] as? [[String: Any]])
  let singleMeta = try #require(singlePayload[0]["track_metadata"] as? [String: Any])
  let singleInfo = try #require(singleMeta["additional_info"] as? [String: Any])
  #expect(singleInfo["ls_device"] as? String == "Studio Mac")
  #expect(singleInfo["ls_device_type"] as? String == "desktop")

  let nowWithDevice = RecordBuilder.playingNow(
    event, version: "0.1.0", device: "Studio Mac", deviceType: "desktop"
  )
  let nowPayload = try #require(nowWithDevice["payload"] as? [[String: Any]])
  let nowMeta = try #require(nowPayload[0]["track_metadata"] as? [String: Any])
  let nowInfo = try #require(nowMeta["additional_info"] as? [String: Any])
  #expect(nowInfo["ls_device"] as? String == "Studio Mac")
  #expect(nowInfo["ls_device_type"] as? String == "desktop")

  // Unset or invalid values are omitted cleanly.
  let singleOmitted = RecordBuilder.single(
    play, version: "0.1.0", device: "   ", deviceType: "smartwatch"
  )
  let omittedPayload = try #require(singleOmitted["payload"] as? [[String: Any]])
  let omittedMeta = try #require(omittedPayload[0]["track_metadata"] as? [String: Any])
  let omittedInfo = try #require(omittedMeta["additional_info"] as? [String: Any])
  #expect(omittedInfo["ls_device"] == nil)
  #expect(omittedInfo["ls_device_type"] == nil)
}
