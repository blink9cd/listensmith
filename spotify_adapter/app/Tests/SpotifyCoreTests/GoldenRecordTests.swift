import Foundation
import Testing

@testable import SpotifyCore

/// One S6 golden contract fixture case paired with its `single` and `playing_now` records.
private struct GoldenCase {
  let name: String
  let single: [String: Any]
  let playingNow: [String: Any]
}

private let goldenVersion = "0.1.0"
private let goldenStartedAt = 1_735_000_000.0
private let goldenMeasuredAt = 1_735_000_042.5

private func buildAppleScriptPayload(_ fields: [String]) -> String {
  fields.joined(separator: AppleScriptParser.fieldSeparator)
}

private struct GoldenSpec {
  let name: String
  let playId: String
  let heardSeconds: Double
  let positionSeconds: Double
  let state: PlayerState
  let device: String?
  let deviceType: String?

  init(
    name: String,
    playId: String,
    heardSeconds: Double,
    positionSeconds: Double,
    state: PlayerState,
    device: String? = nil,
    deviceType: String? = nil
  ) {
    self.name = name
    self.playId = playId
    self.heardSeconds = heardSeconds
    self.positionSeconds = positionSeconds
    self.state = state
    self.device = device
    self.deviceType = deviceType
  }
}

private func makeTrackGoldenCase() throws -> GoldenCase {
  let trackRaw = buildAppleScriptPayload([
    "Playing",
    "42.5",
    "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    "Paper Comet",
    "Velvet Marsh",
    "Tin Harbor",
    "Marsh Collective",
    "214600",
    "4",
    "1",
    "https://i.scdn.co/image/cover-art-track-example",
    "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
  ])
  let snapshot = try AppleScriptParser.parse(trackRaw).get()
  let golden = GoldenSpec(
    name: "track_with_artwork",
    playId: "11111111-1111-4111-8111-111111111111",
    heardSeconds: 180.0,
    positionSeconds: 42.5,
    state: .playing
  )
  return makeGoldenCase(snapshot: snapshot, golden: golden)
}

private func makeEpisodeGoldenCase() throws -> GoldenCase {
  let episodeRaw = buildAppleScriptPayload([
    "Playing",
    "310.0",
    "spotify:episode:512ojhOuo1ktJprKbVcKyQ",
    "Episode 42",
    "",
    "Signal Cast",
    "",
    "1800000",
    "",
    "",
    "https://i.scdn.co/image/cover-art-episode-example",
    "missing value",
  ])
  let snapshot = try AppleScriptParser.parse(episodeRaw).get()
  let golden = GoldenSpec(
    name: "episode_blank_artist",
    playId: "22222222-2222-4222-8222-222222222222",
    heardSeconds: 600.0,
    positionSeconds: 310.0,
    state: .playing
  )
  return makeGoldenCase(snapshot: snapshot, golden: golden)
}

private func makeLocalGoldenCase() throws -> GoldenCase {
  let localRaw = buildAppleScriptPayload([
    "Paused",
    "65.0",
    "spotify:local:Velvet+Marsh:Tin+Harbor:Paper+Comet:214",
    "Paper Comet (Demo)",
    "Velvet Marsh",
    "Tin Harbor",
    "",
    "214000",
    "1",
    "1",
    "missing value",
    "missing value",
  ])
  let snapshot = try AppleScriptParser.parse(localRaw).get()
  let golden = GoldenSpec(
    name: "local_file",
    playId: "33333333-3333-4333-8333-333333333333",
    heardSeconds: 120.0,
    positionSeconds: 65.0,
    state: .paused
  )
  return makeGoldenCase(snapshot: snapshot, golden: golden)
}

private func makeNoticeGoldenCase() throws -> GoldenCase {
  let noticeUserInfo: [AnyHashable: Any] = [
    "Player State": "Playing",
    "Track ID": "spotify:track:7GhIk7Il098yCjg4BQjzvb",
    "Name": "Glass Harbor",
    "Artist": "Northbound Trio",
    "Album": "Night Signals",
    "Album Artist": "Northbound Trio",
    "Duration": 198_000,
    "Playback Position": 41.25,
    "Track Number": 2,
    "Disc Number": 1,
  ]
  let snapshot = try NoticeParser.parse(noticeUserInfo).get()
  let golden = GoldenSpec(
    name: "notice_only_track",
    playId: "44444444-4444-4444-8444-444444444444",
    heardSeconds: 95.0,
    positionSeconds: 41.25,
    state: .playing
  )
  return makeGoldenCase(snapshot: snapshot, golden: golden)
}

private func makeDeviceGoldenCase() throws -> GoldenCase {
  let trackRaw = buildAppleScriptPayload([
    "Playing",
    "42.5",
    "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    "Paper Comet",
    "Velvet Marsh",
    "Tin Harbor",
    "Marsh Collective",
    "214600",
    "4",
    "1",
    "https://i.scdn.co/image/cover-art-track-example",
    "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
  ])
  let snapshot = try AppleScriptParser.parse(trackRaw).get()
  let golden = GoldenSpec(
    name: "track_with_device",
    playId: "55555555-5555-4555-8555-555555555555",
    heardSeconds: 180.0,
    positionSeconds: 42.5,
    state: .playing,
    device: "Studio Mac",
    deviceType: "desktop"
  )
  return makeGoldenCase(snapshot: snapshot, golden: golden)
}

private func makeGoldenCases() throws -> [GoldenCase] {
  try [
    makeTrackGoldenCase(),
    makeEpisodeGoldenCase(),
    makeLocalGoldenCase(),
    makeNoticeGoldenCase(),
    makeDeviceGoldenCase(),
  ]
}

private func makeGoldenCase(snapshot: TrackSnapshot, golden: GoldenSpec) -> GoldenCase {
  let play = ClosedPlay(
    snapshot: snapshot,
    playId: golden.playId,
    piece: 1,
    startedAt: goldenStartedAt,
    heardSeconds: golden.heardSeconds
  )
  let event = NowPlayingEvent(
    snapshot: snapshot,
    playId: golden.playId,
    state: golden.state,
    positionSeconds: golden.positionSeconds,
    measuredAt: goldenMeasuredAt
  )
  return GoldenCase(
    name: golden.name,
    single: RecordBuilder.single(
      play, version: goldenVersion, device: golden.device, deviceType: golden.deviceType
    ),
    playingNow: RecordBuilder.playingNow(
      event, version: goldenVersion, device: golden.device, deviceType: golden.deviceType
    )
  )
}

@Test func emitsAndVerifiesAllGoldenContractRecords() throws {
  let cases = try makeGoldenCases()
  #expect(cases.count == 5)

  let outputDir = ProcessInfo.processInfo.environment["SPOTIFY_GOLDEN_OUT"]
    .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
    .flatMap { $0.isEmpty ? nil : URL(fileURLWithPath: $0, isDirectory: true) }

  if let dir = outputDir {
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
  }

  for fixture in cases {
    let singleData = try RecordBuilder.jsonData(fixture.single)
    let nowData = try RecordBuilder.jsonData(fixture.playingNow)
    #expect(!singleData.isEmpty)
    #expect(!nowData.isEmpty)
    #expect(fixture.single["listen_type"] as? String == "single")
    #expect(fixture.playingNow["listen_type"] as? String == "playing_now")

    if let dir = outputDir {
      let newline = Data("\n".utf8)
      try (singleData + newline).write(
        to: dir.appendingPathComponent("\(fixture.name).single.json"),
        options: .atomic
      )
      try (nowData + newline).write(
        to: dir.appendingPathComponent("\(fixture.name).playing_now.json"),
        options: .atomic
      )
    }
  }
}
