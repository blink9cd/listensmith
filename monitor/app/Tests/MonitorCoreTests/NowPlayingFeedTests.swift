import Foundation
import Testing

@testable import MonitorCore

/// A feed over fakes, with the fakes, for one test.
@MainActor
private struct FeedRig {
  let source = FakeEventSource()
  let clock = FakeClock()
  let feed: NowPlayingFeed

  init() {
    feed = NowPlayingFeed(settings: Sample.settings, source: source, clock: clock)
  }
}

@MainActor
@Test func startingConnectsToTheEventsAddress() {
  let rig = FeedRig()
  #expect(rig.feed.status == .connecting)
  rig.feed.start()
  #expect(rig.source.connections.map(\.url.absoluteString) == ["http://127.0.0.1:47832/events"])
  rig.feed.start()
  #expect(rig.source.connections.count == 1)
}

@MainActor
@Test func aNowEventIsKeptWithItsArrivalTime() throws {
  let rig = FeedRig()
  var changes = 0
  rig.feed.onChange = { changes += 1 }
  rig.feed.start()
  rig.clock.advance(by: 5)
  rig.source.send(Sample.playingFrame)
  #expect(rig.feed.status == .connected)
  let latest = try #require(rig.feed.latest)
  #expect(latest.arrivedAt == 5)
  #expect(latest.view.track?.title == "Glass Harbor")
  #expect(changes == 1)
}

@MainActor
@Test func otherEventsAndBadViewsAreIgnored() {
  let rig = FeedRig()
  rig.feed.start()
  rig.source.send("event: other\ndata: {\"state\":\"playing\"}\n\nevent: now\ndata: nope\n\n")
  #expect(rig.feed.latest == nil)
  #expect(rig.feed.status == .connecting)
}

@MainActor
@Test func anEndedStreamReconnectsOnAnEscalatingSchedule() {
  let rig = FeedRig()
  rig.feed.start()
  rig.source.send(Sample.playingFrame)
  rig.source.end("connection refused")
  #expect(rig.feed.status == .unreachable)
  #expect(rig.feed.latest == nil)
  for _ in 0..<6 {
    rig.clock.advance(by: 60)
    rig.source.end("connection refused")
  }
  #expect(rig.clock.onceDelays == [1, 2, 5, 10, 30, 30, 30])
  #expect(rig.source.connections.count == 7)
}

@MainActor
@Test func aRetryIsConnectingAgainUntilAViewArrives() {
  let rig = FeedRig()
  var changes = 0
  rig.feed.onChange = { changes += 1 }
  rig.feed.start()
  rig.source.end("refused")
  #expect(rig.feed.status == .unreachable)
  rig.clock.advance(by: 1)
  #expect(rig.feed.status == .connecting)
  #expect(changes == 2)
  rig.source.send("event: now\ndata: {\"state\":\"idle\"}\n\n")
  #expect(rig.feed.status == .connected)
}

@MainActor
@Test func aViewAfterReconnectingResetsTheSchedule() {
  let rig = FeedRig()
  rig.feed.start()
  rig.source.end("refused")
  rig.clock.advance(by: 1)
  rig.source.end("refused")
  rig.clock.advance(by: 2)
  rig.source.send("event: now\ndata: {\"state\":\"idle\"}\n\n")
  rig.source.end("reset")
  #expect(rig.clock.onceDelays == [1, 2, 1])
}

@MainActor
@Test func aFreshConnectionStartsAFreshParser() {
  let rig = FeedRig()
  rig.feed.start()
  rig.source.send("event: now\ndata: {\"sta")
  rig.source.end("reset")
  rig.clock.advance(by: 1)
  rig.source.send("event: now\ndata: {\"state\":\"idle\"}\n\n")
  #expect(rig.feed.latest?.view == RelayView(state: .idle))
}

@MainActor
@Test func stoppingCancelsTheStreamAndAnyRetry() {
  let rig = FeedRig()
  rig.feed.start()
  rig.feed.stop()
  #expect(rig.source.connections[0].handle.canceled)
  // A canceled stream may still report its end or a late chunk: neither counts.
  rig.source.connections[0].onEnd("canceled")
  rig.source.connections[0].onChunk(Data(Sample.playingFrame.utf8))
  #expect(rig.clock.onceDelays.isEmpty)
  #expect(rig.feed.latest == nil)
  rig.feed.start()
  rig.source.end("refused")
  rig.feed.stop()
  rig.clock.advance(by: 60)
  #expect(rig.source.connections.count == 2)
}
