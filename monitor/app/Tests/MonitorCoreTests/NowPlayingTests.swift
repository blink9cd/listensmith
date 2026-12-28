import Foundation
import Testing

@testable import MonitorCore

/// The `data` payload of the sample playing frame.
private let playingPayload: String = {
  var parser = SSEParser()
  return parser.feed(Data(Sample.playingFrame.utf8))[0].data
}()

@Test func aPlayingViewDecodesEveryKeyTheMenuUses() throws {
  let view = try #require(RelayView.decode(playingPayload))
  #expect(view.state == .playing)
  #expect(view.positionSeconds == 102)
  #expect(view.rate == 1)
  #expect(view.key == "k-7f3a")
  #expect(view.art == true)
  let track = try #require(view.track)
  #expect(track.artist == "Mara Vell")
  #expect(track.title == "Glass Harbor")
  #expect(track.album == "Low Tide Letters")
  #expect(track.durationSeconds == 268)
  #expect(track.year == 2019)
  #expect(track.favorited == true)
}

@Test func anIdleViewIsItsStateAlone() throws {
  let view = try #require(RelayView.decode("{\"state\": \"idle\"}"))
  #expect(view == RelayView(state: .idle))
}

@Test func theLyricsAndArtistPanelAreIgnored() throws {
  let text = "{\"state\":\"paused\",\"lyrics\":true,\"artist_panel\":{\"name\":\"x\"}}"
  let view = try #require(RelayView.decode(text))
  #expect(view.state == .paused)
}

@Test(arguments: ["{\"state\": \"dancing\"}", "{}", "not json", "[1]"])
func anythingElseIsNoView(text: String) {
  #expect(RelayView.decode(text) == nil)
}

// MARK: ended, the relay's end signal

@Test func endedDecodesWhenTheRelaySendsIt() throws {
  let ended = try #require(RelayView.decode("{\"state\": \"paused\", \"ended\": true}"))
  #expect(ended.ended)
  #expect(ended == RelayView(state: .paused, ended: true))
  let going = try #require(RelayView.decode("{\"state\": \"playing\", \"ended\": false}"))
  #expect(!going.ended)
}

/// An older relay sends no `ended`: it reads as false, so the views never end on their own.
@Test func aMissingEndedReadsAsFalse() throws {
  let view = try #require(RelayView.decode(playingPayload))
  #expect(!view.ended)
  #expect(!RelayView(state: .playing).ended)
}

@Test func anEndedThatIsNotABooleanIsNoView() {
  #expect(RelayView.decode("{\"state\": \"playing\", \"ended\": \"yes\"}") == nil)
}

// MARK: lyrics_cached, auto-fetched lyrics marker

@Test func lyricsCachedDecodesTrueDefaultsFalseAndRejectsNonBoolean() throws {
  let cached = try #require(
    RelayView.decode("{\"state\": \"playing\", \"lyrics_cached\": true}"))
  #expect(cached.lyricsCached)
  #expect(cached == RelayView(state: .playing, lyricsCached: true))

  let local = try #require(RelayView.decode(playingPayload))
  #expect(!local.lyricsCached)
  #expect(!RelayView(state: .playing).lyricsCached)

  let explicitFalse = try #require(
    RelayView.decode("{\"state\": \"playing\", \"lyrics_cached\": false}"))
  #expect(!explicitFalse.lyricsCached)

  #expect(RelayView.decode("{\"state\": \"playing\", \"lyrics_cached\": \"yes\"}") == nil)
}

@Test func elapsedCountsOnFromArrivalWhilePlaying() {
  let arrived = ArrivedView(
    view: RelayView(state: .playing, positionSeconds: 100, rate: 1), arrivedAt: 50)
  #expect(arrived.position(at: 50) == 100)
  #expect(arrived.position(at: 52.5) == 102.5)
}

@Test func elapsedFollowsTheRate() {
  let arrived = ArrivedView(
    view: RelayView(state: .playing, positionSeconds: 10, rate: 2), arrivedAt: 0)
  #expect(arrived.position(at: 3) == 16)
}

@Test(arguments: [PlayState.paused, .stale])
func elapsedHoldsStillWhenNotPlaying(state: PlayState) {
  let arrived = ArrivedView(view: RelayView(state: state, positionSeconds: 30), arrivedAt: 0)
  #expect(arrived.position(at: 40) == 30)
}

@Test func elapsedStaysWithinZeroAndTheDuration() {
  let track = RelayTrack(durationSeconds: 60)
  let late = ArrivedView(
    view: RelayView(state: .playing, positionSeconds: 59, track: track), arrivedAt: 0)
  #expect(late.position(at: 10) == 60)
  let early = ArrivedView(view: RelayView(state: .playing, positionSeconds: -4), arrivedAt: 0)
  #expect(early.position(at: 1) == 0)
  let unknown = ArrivedView(view: RelayView(state: .paused), arrivedAt: 0)
  #expect(unknown.position(at: 9) == 0)
}
