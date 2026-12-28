import Foundation
import XCTest

@testable import PodcastsCore

final class RecordBuilderTests: XCTestCase {
  private func makeEpisode(
    uuid: String = "ep-1",
    storeTrackId: Int64? = 1_000_808_332_992,
    episodeTitle: String = "Episode 42: Swift Concurrency",
    showTitle: String = "Systems Radio",
    author: String? = "Jane Doe",
    durationSeconds: Double? = 1800.4,
    playheadSeconds: Double = 120.0,
    playState: Int = 1,
    playCount: Int = 0,
    lastDatePlayedUnix: Double = 1_750_000_000.0,
    episodeArtworkTemplate: String? =
      "https://is1-ssl.mzstatic.com/image/thumb/Podcasts211/v4/00/00/00/ep.jpg/{w}x{h}bb.{f}",
    podcastImageUrl: String? = "https://example.invalid/show-cover.jpg",
    playbackRate: Double? = nil
  ) -> EpisodeRow {
    EpisodeRow(
      uuid: uuid,
      storeTrackId: storeTrackId,
      guid: "guid-\(uuid)",
      episodeTitle: episodeTitle,
      showTitle: showTitle,
      author: author,
      durationSeconds: durationSeconds,
      playheadSeconds: playheadSeconds,
      playState: playState,
      playCount: playCount,
      manuallySet: false,
      lastDatePlayedUnix: lastDatePlayedUnix,
      episodeArtworkTemplate: episodeArtworkTemplate,
      podcastImageUrl: podcastImageUrl,
      playbackRate: playbackRate
    )
  }

  func testSingleLivePayloadFieldsAndArtworkExpansion() throws {
    let episode = makeEpisode()
    let play = ClosedPlay(
      episode: episode,
      playId: "11111111-2222-4333-8444-555555555555",
      piece: 1,
      listenedAt: 1_750_000_100,
      durationPlayedMs: 65_000,
      isLive: true
    )

    let record = RecordBuilder.single(
      play,
      version: "0.1.0",
      device: "Studio Mac",
      deviceType: "desktop"
    )
    XCTAssertEqual(record["listen_type"] as? String, "single")

    let payload = try XCTUnwrap(record["payload"] as? [[String: Any]])
    XCTAssertEqual(payload.count, 1)
    let item = payload[0]
    XCTAssertEqual(item["listened_at"] as? Int, 1_750_000_100)

    let meta = try XCTUnwrap(item["track_metadata"] as? [String: Any])
    XCTAssertEqual(meta["artist_name"] as? String, "Systems Radio")
    XCTAssertEqual(meta["track_name"] as? String, "Episode 42: Swift Concurrency")
    XCTAssertEqual(meta["release_name"] as? String, "Jane Doe")

    let info = try XCTUnwrap(meta["additional_info"] as? [String: Any])
    XCTAssertEqual(info["submission_client"] as? String, "podcasts_adapter")
    XCTAssertEqual(info["submission_client_version"] as? String, "0.1.0")
    XCTAssertEqual(info["media_player"] as? String, "Podcasts")
    XCTAssertEqual(info["ls_media_type"] as? String, "podcast")
    XCTAssertEqual(info["duration_ms"] as? Int, 1_800_400)
    XCTAssertEqual(info["duration_played_ms"] as? Int, 65_000)
    XCTAssertNil(info["duration"])
    XCTAssertNil(info["duration_played"])
    XCTAssertEqual(info["ls_play_id"] as? String, "11111111-2222-4333-8444-555555555555")
    XCTAssertEqual(info["ls_piece"] as? Int, 1)
    XCTAssertEqual(info["ls_source"] as? String, "catalog")
    XCTAssertEqual(info["ls_catalog_provider"] as? String, "apple_podcasts")
    XCTAssertEqual(info["ls_catalog_id"] as? String, "1000808332992")
    XCTAssertEqual(
      info["ls_artwork_url"] as? String,
      "https://is1-ssl.mzstatic.com/image/thumb/Podcasts211/v4/00/00/00/ep.jpg/1200x1200bb.jpg"
    )
    XCTAssertEqual(info["ls_device"] as? String, "Studio Mac")
    XCTAssertEqual(info["ls_device_type"] as? String, "desktop")
  }

  func testSingleSyncedJumpOmitsDeviceFields() throws {
    let play = ClosedPlay(
      episode: makeEpisode(),
      playId: "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
      piece: 2,
      listenedAt: 1_750_000_200,
      durationPlayedMs: 300_000,
      isLive: false
    )

    let record = RecordBuilder.single(
      play,
      version: "0.1.0",
      device: "Studio Mac",
      deviceType: "desktop"
    )
    let payload = try XCTUnwrap(record["payload"] as? [[String: Any]])
    let meta = try XCTUnwrap(payload[0]["track_metadata"] as? [String: Any])
    let info = try XCTUnwrap(meta["additional_info"] as? [String: Any])

    XCTAssertNil(info["ls_device"])
    XCTAssertNil(info["ls_device_type"])
    XCTAssertEqual(info["ls_piece"] as? Int, 2)
  }

  func testArtworkFallbackToPodcastImageUrlAndRejectsInsecureHTTP() throws {
    let fallbackEpisode = makeEpisode(
      episodeArtworkTemplate: "http://insecure.invalid/{w}x{h}bb.{f}",
      podcastImageUrl: "https://cdn.example.invalid/podcast.jpg"
    )
    let fallbackPlay = ClosedPlay(
      episode: fallbackEpisode,
      playId: "11111111-2222-4333-8444-555555555555",
      piece: 1,
      listenedAt: 1_750_000_100,
      durationPlayedMs: 10_000,
      isLive: true
    )
    let fallbackRecord = RecordBuilder.single(fallbackPlay, version: "0.1.0")
    let fallbackInfo = try extractAdditionalInfo(from: fallbackRecord)
    XCTAssertEqual(
      fallbackInfo["ls_artwork_url"] as? String,
      "https://cdn.example.invalid/podcast.jpg"
    )

    let noValidArtworkEpisode = makeEpisode(
      episodeArtworkTemplate: nil,
      podcastImageUrl: "http://insecure.invalid/cover.jpg"
    )
    let noArtPlay = ClosedPlay(
      episode: noValidArtworkEpisode,
      playId: "11111111-2222-4333-8444-555555555555",
      piece: 1,
      listenedAt: 1_750_000_100,
      durationPlayedMs: 10_000,
      isLive: true
    )
    let noArtRecord = RecordBuilder.single(noArtPlay, version: "0.1.0")
    let noArtInfo = try extractAdditionalInfo(from: noArtRecord)
    XCTAssertNil(noArtInfo["ls_artwork_url"])
  }

  func testOmitsReleaseNameWhenAuthorEqualsShowTitleOrEmpty() throws {
    let sameAuthor = makeEpisode(showTitle: "Systems Radio", author: "Systems Radio")
    let samePlay = ClosedPlay(
      episode: sameAuthor,
      playId: "11111111-2222-4333-8444-555555555555",
      piece: 1,
      listenedAt: 1_750_000_100,
      durationPlayedMs: 10_000,
      isLive: true
    )
    let sameRecord = RecordBuilder.single(samePlay, version: "0.1.0")
    let sameMeta = try extractTrackMetadata(from: sameRecord)
    XCTAssertNil(sameMeta["release_name"])

    let blankAuthor = makeEpisode(author: "   ")
    let blankPlay = ClosedPlay(
      episode: blankAuthor,
      playId: "11111111-2222-4333-8444-555555555555",
      piece: 1,
      listenedAt: 1_750_000_100,
      durationPlayedMs: 10_000,
      isLive: true
    )
    let blankRecord = RecordBuilder.single(blankPlay, version: "0.1.0")
    let blankMeta = try extractTrackMetadata(from: blankRecord)
    XCTAssertNil(blankMeta["release_name"])
  }

  func testOmitsCatalogFieldsWhenStoreTrackIdNilOrNonPositive() throws {
    for trackId in [nil, Int64(0), Int64(-5)] {
      let episode = makeEpisode(storeTrackId: trackId, durationSeconds: 0)
      let play = ClosedPlay(
        episode: episode,
        playId: "11111111-2222-4333-8444-555555555555",
        piece: 1,
        listenedAt: 1_750_000_100,
        durationPlayedMs: 10_000,
        isLive: true
      )
      let info = try extractAdditionalInfo(from: RecordBuilder.single(play, version: "0.1.0"))
      XCTAssertNil(info["ls_source"])
      XCTAssertNil(info["ls_catalog_provider"])
      XCTAssertNil(info["ls_catalog_id"])
      XCTAssertNil(info["duration_ms"])
    }
  }

  func testPlayingNowPayloadIncludesLiveFieldsAndDevice() throws {
    let event = NowPlayingEvent(
      episode: makeEpisode(),
      playId: "11111111-2222-4333-8444-555555555555",
      state: .playing,
      positionSeconds: 42.5,
      measuredAt: 1_750_000_123.5
    )

    let record = RecordBuilder.playingNow(
      event,
      version: "0.1.0",
      device: "Studio Mac",
      deviceType: "desktop"
    )
    XCTAssertEqual(record["listen_type"] as? String, "playing_now")
    let payload = try XCTUnwrap(record["payload"] as? [[String: Any]])
    XCTAssertNil(payload[0]["listened_at"])

    let info = try extractAdditionalInfo(from: record)
    XCTAssertEqual(info["ls_state"] as? String, "playing")
    XCTAssertEqual(info["ls_position_seconds"] as? Double, 42.5)
    XCTAssertEqual(info["ls_measured_at"] as? Double, 1_750_000_123.5)
    XCTAssertEqual(info["ls_play_id"] as? String, "11111111-2222-4333-8444-555555555555")
    XCTAssertEqual(info["ls_device"] as? String, "Studio Mac")
    XCTAssertEqual(info["ls_device_type"] as? String, "desktop")
    XCTAssertNil(info["duration_played_ms"])
    XCTAssertNil(info["ls_piece"])
  }

  func testPlayingNowClampsNonFiniteDoublesToLowerBounds() throws {
    let event = NowPlayingEvent(
      episode: makeEpisode(),
      playId: "11111111-2222-4333-8444-555555555555",
      state: .playing,
      positionSeconds: .nan,
      measuredAt: .infinity
    )
    let record = RecordBuilder.playingNow(event, version: "0.1.0")
    let info = try extractAdditionalInfo(from: record)
    XCTAssertEqual(info["ls_position_seconds"] as? Double, 0.0)
    XCTAssertEqual(info["ls_measured_at"] as? Double, 1_033_430_400.0)
  }

  private func extractTrackMetadata(from record: [String: Any]) throws -> [String: Any] {
    let payload = try XCTUnwrap(record["payload"] as? [[String: Any]])
    return try XCTUnwrap(payload[0]["track_metadata"] as? [String: Any])
  }

  private func extractAdditionalInfo(from record: [String: Any]) throws -> [String: Any] {
    let meta = try extractTrackMetadata(from: record)
    return try XCTUnwrap(meta["additional_info"] as? [String: Any])
  }
}

final class RecordBuilderPlaybackRateTests: XCTestCase {
  func testPlayingNowIncludesValidNonDefaultPlaybackRateAndOmitsDefaultOrInvalid() throws {
    let validCases: [(Double, Double)] = [(1.5, 1.5), (0.75, 0.75), (16.0, 16.0)]
    for (rate, expected) in validCases {
      let info = try playingNowInfo(playbackRate: rate)
      XCTAssertEqual(info["ls_rate"] as? Double, expected)
    }

    let omittedCases: [Double?] = [nil, 1.0, 0.0, -1.5, 16.01, .nan, .infinity]
    for rate in omittedCases {
      let info = try playingNowInfo(playbackRate: rate)
      XCTAssertNil(info["ls_rate"])
    }
  }

  private func playingNowInfo(playbackRate: Double?) throws -> [String: Any] {
    let episode = EpisodeRow(
      uuid: "ep-rate",
      episodeTitle: "Episode Rate",
      showTitle: "Sample Show",
      playheadSeconds: 10,
      playState: 1,
      playCount: 0,
      manuallySet: false,
      lastDatePlayedUnix: 1_750_000_123.5,
      playbackRate: playbackRate
    )
    let event = NowPlayingEvent(
      episode: episode,
      playId: "11111111-2222-4333-8444-555555555555",
      state: .playing,
      positionSeconds: 10,
      measuredAt: 1_750_000_123.5
    )
    let record = RecordBuilder.playingNow(event, version: "0.1.0")
    let payload = try XCTUnwrap(record["payload"] as? [[String: Any]])
    let meta = try XCTUnwrap(payload[0]["track_metadata"] as? [String: Any])
    return try XCTUnwrap(meta["additional_info"] as? [String: Any])
  }
}
