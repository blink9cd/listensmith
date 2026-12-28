import Foundation
import Testing

@testable import PodcastsCore

/// One golden contract fixture entry paired with its output filename and serialized dictionary.
private struct GoldenRecord {
  let filename: String
  let expectedListenType: String
  let record: [String: Any]
}

private let goldenVersion = "0.1.0"
private let goldenListenedAt = 1_750_000_100
private let goldenMeasuredAt = 1_750_000_123.5

private func makeLiveEpisode() -> EpisodeRow {
  EpisodeRow(
    uuid: "ep-live-1",
    storeTrackId: 1_000_808_332_992,
    guid: "guid-live-1",
    episodeTitle: "Episode 42: Swift Concurrency",
    showTitle: "Systems Radio",
    author: "Jane Doe",
    durationSeconds: 1800.4,
    playheadSeconds: 42.5,
    playState: 1,
    playCount: 0,
    manuallySet: false,
    lastDatePlayedUnix: 1_750_000_100.0,
    episodeArtworkTemplate:
      "https://is1-ssl.mzstatic.com/image/thumb/Podcasts211/v4/00/00/00/ep.jpg/{w}x{h}bb.{f}",
    podcastImageUrl: "https://cdn.example.invalid/show-cover.jpg"
  )
}

private func makeLiveGoldenRecords() -> [GoldenRecord] {
  let liveEpisode = makeLiveEpisode()
  let livePlay = ClosedPlay(
    episode: liveEpisode,
    playId: "11111111-2222-4333-8444-555555555555",
    piece: 1,
    listenedAt: goldenListenedAt,
    durationPlayedMs: 65_000,
    isLive: true
  )
  let liveEvent = NowPlayingEvent(
    episode: liveEpisode,
    playId: "11111111-2222-4333-8444-555555555555",
    state: .playing,
    positionSeconds: 42.5,
    measuredAt: goldenMeasuredAt
  )
  return [
    GoldenRecord(
      filename: "catalog_episode_live.single.json",
      expectedListenType: "single",
      record: RecordBuilder.single(
        livePlay,
        version: goldenVersion,
        device: "Studio Mac",
        deviceType: "desktop"
      )
    ),
    GoldenRecord(
      filename: "catalog_episode_live.playing_now.json",
      expectedListenType: "playing_now",
      record: RecordBuilder.playingNow(
        liveEvent,
        version: goldenVersion,
        device: "Studio Mac",
        deviceType: "desktop"
      )
    ),
  ]
}

private func makeSyncedGoldenRecord() -> GoldenRecord {
  let syncedEpisode = EpisodeRow(
    uuid: "ep-synced-2",
    storeTrackId: 1_000_808_332_993,
    guid: "guid-synced-2",
    episodeTitle: "Episode 43: WAL Recovery",
    showTitle: "Systems Radio",
    author: "Systems Radio",
    durationSeconds: 2400.0,
    playheadSeconds: 0.0,
    playState: 0,
    playCount: 1,
    manuallySet: false,
    lastDatePlayedUnix: 1_750_000_200.0,
    episodeArtworkTemplate: nil,
    podcastImageUrl: "https://cdn.example.invalid/show-cover.jpg"
  )
  let syncedPlay = ClosedPlay(
    episode: syncedEpisode,
    playId: "22222222-3333-4444-8555-666666666666",
    piece: 1,
    listenedAt: goldenListenedAt + 100,
    durationPlayedMs: 2_400_000,
    isLive: false
  )
  return GoldenRecord(
    filename: "catalog_episode_synced.single.json",
    expectedListenType: "single",
    record: RecordBuilder.single(
      syncedPlay,
      version: goldenVersion,
      device: "Studio Mac",
      deviceType: "desktop"
    )
  )
}

private func makeNonCatalogGoldenRecords() -> [GoldenRecord] {
  let nonCatalogEpisode = EpisodeRow(
    uuid: "ep-private-3",
    storeTrackId: nil,
    guid: "guid-private-3",
    episodeTitle: "Bonus Q&A",
    showTitle: "Private Feed",
    author: nil,
    durationSeconds: 900.0,
    playheadSeconds: 120.0,
    playState: 1,
    playCount: 0,
    manuallySet: false,
    lastDatePlayedUnix: 1_750_000_300.0,
    episodeArtworkTemplate: nil,
    podcastImageUrl: nil
  )
  let nonCatalogPlay = ClosedPlay(
    episode: nonCatalogEpisode,
    playId: "33333333-4444-4555-8666-777777777777",
    piece: 1,
    listenedAt: goldenListenedAt + 200,
    durationPlayedMs: 120_000,
    isLive: true
  )
  let nonCatalogEvent = NowPlayingEvent(
    episode: nonCatalogEpisode,
    playId: "33333333-4444-4555-8666-777777777777",
    state: .paused,
    positionSeconds: 120.0,
    measuredAt: goldenMeasuredAt + 200.0
  )
  return [
    GoldenRecord(
      filename: "non_catalog_episode.single.json",
      expectedListenType: "single",
      record: RecordBuilder.single(nonCatalogPlay, version: goldenVersion)
    ),
    GoldenRecord(
      filename: "non_catalog_episode.playing_now.json",
      expectedListenType: "playing_now",
      record: RecordBuilder.playingNow(nonCatalogEvent, version: goldenVersion)
    ),
  ]
}

private func makeGoldenRecords() -> [GoldenRecord] {
  makeLiveGoldenRecords() + [makeSyncedGoldenRecord()] + makeNonCatalogGoldenRecords()
}

@Test func emitsAndVerifiesAllGoldenContractRecords() throws {
  let records = makeGoldenRecords()
  #expect(records.count == 5)

  let outputDir = ProcessInfo.processInfo.environment["PODCASTS_GOLDEN_OUT"]
    .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
    .flatMap { $0.isEmpty ? nil : URL(fileURLWithPath: $0, isDirectory: true) }

  if let dir = outputDir {
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
  }

  for fixture in records {
    let data = try RecordBuilder.jsonData(fixture.record)
    #expect(!data.isEmpty)
    #expect(fixture.record["listen_type"] as? String == fixture.expectedListenType)

    if let dir = outputDir {
      let newline = Data("\n".utf8)
      try (data + newline).write(
        to: dir.appendingPathComponent(fixture.filename),
        options: .atomic
      )
    }
  }
}
