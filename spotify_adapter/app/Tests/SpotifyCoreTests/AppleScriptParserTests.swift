import Foundation
import Testing

@testable import SpotifyCore

/// Joins the 12 AppleScript output fields with the ASCII unit separator.
private func joinFields(_ fields: [String]) -> String {
  fields.joined(separator: AppleScriptParser.fieldSeparator)
}

@Test func parsesValidAppleScriptTrackSnapshot() throws {
  let raw =
    joinFields([
      "playing",
      "42.75",
      "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
      "Paper Comet",
      "Velvet Marsh",
      "Tin Harbor",
      "Marsh Collective",
      "214500",
      "3",
      "1",
      "https://i.scdn.co/image/cover-art-example",
      "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
    ]) + "\n"

  let snapshot = try AppleScriptParser.parse(raw).get()
  #expect(snapshot.kind == .track)
  #expect(snapshot.state == .playing)
  #expect(snapshot.positionSeconds == 42.75)
  #expect(snapshot.trackId == "spotify:track:4uLU6hMCjMI75M1A2tKUQC")
  #expect(snapshot.title == "Paper Comet")
  #expect(snapshot.artist == "Velvet Marsh")
  #expect(snapshot.album == "Tin Harbor")
  #expect(snapshot.albumArtist == "Marsh Collective")
  #expect(snapshot.durationSeconds == 214.5)
  #expect(snapshot.trackNumber == 3)
  #expect(snapshot.discNumber == 1)
  #expect(snapshot.artworkUrl == "https://i.scdn.co/image/cover-art-example")
  #expect(snapshot.spotifyUrl == "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC")
}

@Test func treatsAppleScriptMissingValueTokensAsNil() throws {
  let raw = joinFields([
    "paused",
    "missing value",
    "spotify:track:abc123",
    "Paper Comet",
    "Velvet Marsh",
    "missing value",
    "missing value",
    "missing value",
    "missing value",
    "missing value",
    "missing value",
    "missing value",
  ])

  let snapshot = try AppleScriptParser.parse(raw).get()
  #expect(snapshot.state == .paused)
  #expect(snapshot.positionSeconds == nil)
  #expect(snapshot.album == nil)
  #expect(snapshot.albumArtist == nil)
  #expect(snapshot.durationSeconds == nil)
  #expect(snapshot.trackNumber == nil)
  #expect(snapshot.discNumber == nil)
  #expect(snapshot.artworkUrl == nil)
  #expect(snapshot.spotifyUrl == nil)
}

@Test func parsesStoppedAppleScriptOutputWithoutTrackMetadata() throws {
  let raw =
    joinFields([
      "stopped", "", "", "", "", "", "", "", "", "", "", "",
    ]) + "\r\n"

  let snapshot = try AppleScriptParser.parse(raw).get()
  #expect(snapshot.state == .stopped)
  #expect(snapshot.trackId.isEmpty)
}

@Test func parsesAdAndPodcastEpisodeAndLocalFromAppleScript() throws {
  let adRaw = joinFields([
    "playing", "5.0", "spotify:ad:999", "", "", "", "", "30000", "", "", "", "",
  ])
  let adSnapshot = try AppleScriptParser.parse(adRaw).get()
  #expect(adSnapshot.kind == .advertisement)

  let episodeRaw = joinFields([
    "playing", "60.0", "spotify:episode:ep123", "Ep 1", "", "Show Name", "", "1200000", "", "",
    "https://i.scdn.co/image/ep123", "https://open.spotify.com/episode/ep123",
  ])
  let episode = try AppleScriptParser.parse(episodeRaw).get()
  #expect(episode.kind == .episode)
  #expect(episode.artist == "Show Name")
  #expect(episode.album == "Show Name")

  let localRaw = joinFields([
    "playing", "12.0", "spotify:local:Artist:Album:Song:200", "Song", "Artist", "Album", "",
    "200000", "1", "1", "", "",
  ])
  let local = try AppleScriptParser.parse(localRaw).get()
  #expect(local.kind == .local)
}

@Test func rejectsMalformedFieldCountAndBadStateInAppleScript() {
  #expect(AppleScriptParser.parse("playing\u{1F}10.0") == .failure(.malformedPayload))

  let emptyState = joinFields(["", "0", "spotify:track:a", "T", "A", "", "", "", "", "", "", ""])
  #expect(AppleScriptParser.parse(emptyState) == .failure(.missingPlayerState))

  let badState = joinFields(["idle", "0", "spotify:track:a", "T", "A", "", "", "", "", "", "", ""])
  #expect(AppleScriptParser.parse(badState) == .failure(.unknownPlayerState))
}

@Test func unescapesUnitSeparatorAndPercentWithoutDoubleDecoding() throws {
  let raw = joinFields([
    "playing",
    "12.0",
    "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    "Part A%1FPart B%1fPart C",
    "100%25 Pure",
    "Literal %251F Tag",
    "",
    "180000",
    "1",
    "1",
    "",
    "",
  ])
  let snapshot = try AppleScriptParser.parse(raw).get()
  #expect(snapshot.title == "Part A\u{1F}Part B\u{1F}Part C")
  #expect(snapshot.artist == "100% Pure")
  #expect(snapshot.album == "Literal %1F Tag")
  #expect(SpotifyAppleScript.currentTrackSource.contains("with timeout of 5 seconds"))
  #expect(SpotifyAppleScript.currentTrackSource.contains("on escapeField("))
}

@Test func unescapesScalarsWithCombiningMarksWithoutFusingPercent() throws {
  let raw = joinFields([
    "playing",
    "12.0",
    "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    "100%25\u{0301} Pure",
    "A%\u{0301}B",
    "Part%1F\u{0301}End",
    "",
    "180000",
    "1",
    "1",
    "",
    "",
  ])
  let snapshot = try AppleScriptParser.parse(raw).get()
  #expect(snapshot.title == "100%\u{0301} Pure")
  #expect(snapshot.artist == "A%\u{0301}B")
  #expect(snapshot.album == "Part\u{1F}\u{0301}End")
}
