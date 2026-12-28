import Foundation
import Testing

@testable import SpotifyCore

private func makeNowPlayingEvent(
  trackId: String,
  title: String,
  positionSeconds: Double
) -> NowPlayingEvent {
  NowPlayingEvent(
    snapshot: TrackSnapshot(
      kind: .track,
      trackId: trackId,
      title: title,
      artist: "Test Artist",
      album: "Test Album",
      durationSeconds: 180.0,
      positionSeconds: positionSeconds,
      state: .playing
    ),
    playId: "12345678-1234-4123-8123-123456789abc",
    state: .playing,
    positionSeconds: positionSeconds,
    measuredAt: 1_735_000_000.0 + positionSeconds
  )
}

/// Deterministic fake HTTP client that pauses on the first request until explicitly released,
/// allowing tests to prove 1-in-flight + 1-waiting-slot coalescing without timing races.
private actor GatedHTTPClient: HTTPClient {
  private var firstRequestStartedContinuation: CheckedContinuation<Void, Never>?
  private var releaseFirstRequestContinuation: CheckedContinuation<Void, Never>?
  private var firstStarted = false
  private var firstReleased = false
  private let nextResult: HTTPResult

  private(set) var sentBodies: [Data] = []
  private(set) var sentTimeouts: [TimeInterval] = []
  private(set) var sentHeaders: [[String: String]] = []

  init(result: HTTPResult = .response(status: 200, body: Data())) {
    self.nextResult = result
  }

  func waitForFirstRequestToStart() async {
    if firstStarted { return }
    await withCheckedContinuation { cont in
      firstRequestStartedContinuation = cont
    }
  }

  func releaseFirstRequest() {
    firstReleased = true
    let cont = releaseFirstRequestContinuation
    releaseFirstRequestContinuation = nil
    cont?.resume()
  }

  func post(url: URL, headers: [String: String], body: Data, timeout: TimeInterval) async
    -> HTTPResult
  {
    let isFirst = sentBodies.isEmpty
    sentBodies.append(body)
    sentTimeouts.append(timeout)
    sentHeaders.append(headers)
    if isFirst {
      firstStarted = true
      let startedCont = firstRequestStartedContinuation
      firstRequestStartedContinuation = nil
      startedCont?.resume()

      if !firstReleased {
        await withCheckedContinuation { cont in
          releaseFirstRequestContinuation = cont
        }
      }
    }
    return nextResult
  }
}

@Test @MainActor func nowPlayingSinkCoalescesToOneInFlightAndOneWaitingSlot() async throws {
  let client = GatedHTTPClient()
  let relayURL = URL(string: "http://127.0.0.1:47832/1/submit-listens")!
  let sink = NetworkNowPlayingSink(
    client: client,
    relayURL: { relayURL },
    token: { "relay-token" },
    version: "0.1.0"
  )

  // Event 1 goes in-flight immediately.
  sink.publish(makeNowPlayingEvent(trackId: "spotify:track:1", title: "One", positionSeconds: 1.0))
  await client.waitForFirstRequestToStart()

  // While event 1 is in-flight, publish events 2, 3, 4.
  // Event 4 must overwrite events 2 and 3 in the single waiting slot.
  sink.publish(makeNowPlayingEvent(trackId: "spotify:track:2", title: "Two", positionSeconds: 2.0))
  sink.publish(
    makeNowPlayingEvent(trackId: "spotify:track:3", title: "Three", positionSeconds: 3.0))
  sink.publish(makeNowPlayingEvent(trackId: "spotify:track:4", title: "Four", positionSeconds: 4.0))

  await client.releaseFirstRequest()
  await sink.waitUntilIdle()

  let bodies = await client.sentBodies
  let timeouts = await client.sentTimeouts
  let headers = await client.sentHeaders
  #expect(bodies.count == 2)
  #expect(timeouts == [NetworkNowPlayingSink.timeout, NetworkNowPlayingSink.timeout])
  #expect(NetworkNowPlayingSink.timeout == 2.0)
  #expect(headers[0]["Authorization"] == "Token relay-token")

  let titles = try bodies.map { body -> String in
    let obj = try #require(try JSONSerialization.jsonObject(with: body) as? [String: Any])
    let payload = try #require(obj["payload"] as? [[String: Any]])
    let meta = try #require(payload[0]["track_metadata"] as? [String: Any])
    return try #require(meta["track_name"] as? String)
  }
  #expect(titles == ["One", "Four"])
}

@Test @MainActor func nowPlayingSinkDropsErrorsCleanlyWithoutRetrying() async {
  let client = GatedHTTPClient(result: .failed(reason: "connection refused"))
  await client.releaseFirstRequest()
  let relayURL = URL(string: "http://127.0.0.1:47832/1/submit-listens")!
  let sink = NetworkNowPlayingSink(
    client: client,
    relayURL: { relayURL },
    token: { "relay-token" },
    version: "0.1.0"
  )

  sink.publish(makeNowPlayingEvent(trackId: "spotify:track:1", title: "One", positionSeconds: 1.0))
  await sink.waitUntilIdle()

  let count = await client.sentBodies.count
  #expect(count == 1)
  #expect(sink.lastOkAt == nil)
  #expect(sink.lastError != nil)
}

@Test @MainActor func nowPlayingSinkRejectsNonLoopbackURLWithoutCallingClient() async {
  let client = GatedHTTPClient()
  await client.releaseFirstRequest()
  let externalURL = URL(string: "https://example.com/1/submit-listens")!
  let sink = NetworkNowPlayingSink(
    client: client,
    relayURL: { externalURL },
    token: { "relay-token" },
    version: "0.1.0"
  )

  sink.publish(makeNowPlayingEvent(trackId: "spotify:track:1", title: "One", positionSeconds: 1.0))
  await sink.waitUntilIdle()

  #expect(await client.sentBodies.isEmpty)
  #expect(sink.lastOkAt == nil)
  #expect(sink.lastError == "non-loopback relay url refused")
}
