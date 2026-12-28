import Foundation
import MonitorCore
import Testing

import protocol MenubarKitCore.Cancellable

@testable import MonitorLive

/// What one live fetch delivered: every outcome `done` was called with.
@MainActor
private final class Outcomes {
  var all: [FetchOutcome] = []

  /// Whether any outcome was a success.
  var anyFetched: Bool {
    all.contains { outcome in
      if case .fetched = outcome { return true }
      return false
    }
  }
}

/// Poll every 20 ms, up to `seconds`, until `done` holds.
@MainActor
private func waitUntil(seconds: Double, _ done: () -> Bool) async -> Bool {
  let deadline = ProcessInfo.processInfo.systemUptime + seconds
  while !done(), ProcessInfo.processInfo.systemUptime < deadline {
    try? await Task.sleep(for: .milliseconds(20))
  }
  return done()
}

/// A reply with `status` and `body`, its length stated, closing the connection after it.
private func reply(_ status: String, body: String) -> Data {
  let head =
    "HTTP/1.1 \(status)\r\nContent-Type: application/json\r\n"
    + "Content-Length: \(body.utf8.count)\r\nConnection: close\r\n\r\n"
  return Data((head + body).utf8)
}

/// Fetch an invented `/lyrics/<key>` from `server` with `maxBytes`, recording each outcome.
@MainActor
private func fetch(from server: LoopbackServer, maxBytes: Int, into outcomes: Outcomes) throws
  -> any Cancellable
{
  let url = try #require(URL(string: "http://127.0.0.1:\(server.port)/lyrics/invented-key"))
  return URLSessionFetcher().fetch(url, timeoutSeconds: 5, maxBytes: maxBytes) {
    outcomes.all.append($0)
  }
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aTwoHundredBodyArrives() async throws {
  let body = "{\"kind\":\"none\"}"
  let server = try LoopbackServer(reply: reply("200 OK", body: body))
  defer { server.stop() }
  let outcomes = Outcomes()
  let handle = try fetch(from: server, maxBytes: 1024, into: outcomes)
  defer { handle.cancel() }
  #expect(await waitUntil(seconds: 10) { !outcomes.all.isEmpty })
  #expect(outcomes.all == [.fetched(Data(body.utf8))])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aNotFoundIsAFailure() async throws {
  let server = try LoopbackServer(reply: reply("404 Not Found", body: ""))
  defer { server.stop() }
  let outcomes = Outcomes()
  let handle = try fetch(from: server, maxBytes: 1024, into: outcomes)
  defer { handle.cancel() }
  #expect(await waitUntil(seconds: 10) { !outcomes.all.isEmpty })
  #expect(outcomes.all == [.failed("the relay answered HTTP 404")])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aStatedLengthOverTheCapIsAFailure() async throws {
  let body = String(repeating: "x", count: 64)
  let server = try LoopbackServer(reply: reply("200 OK", body: body))
  defer { server.stop() }
  let outcomes = Outcomes()
  let handle = try fetch(from: server, maxBytes: 16, into: outcomes)
  defer { handle.cancel() }
  #expect(await waitUntil(seconds: 10) { !outcomes.all.isEmpty })
  #expect(outcomes.all == [.failed("the answer is over 16 bytes")])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func anUnstatedLengthOverTheCapIsAFailure() async throws {
  // No Content-Length, so only the byte-at-a-time read can stop the body at the cap.
  let head = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n"
  let server = try LoopbackServer(reply: Data((head + String(repeating: "x", count: 64)).utf8))
  defer { server.stop() }
  let outcomes = Outcomes()
  let handle = try fetch(from: server, maxBytes: 16, into: outcomes)
  defer { handle.cancel() }
  #expect(await waitUntil(seconds: 10) { !outcomes.all.isEmpty })
  #expect(outcomes.all == [.failed("the answer is over 16 bytes")])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aFetchCanceledBeforeItsAnswerNeverSucceeds() async throws {
  let server = try LoopbackServer(reply: reply("200 OK", body: "{\"kind\":\"none\"}"))
  defer { server.stop() }
  let outcomes = Outcomes()
  let handle = try fetch(from: server, maxBytes: 1024, into: outcomes)
  handle.cancel()
  // Long enough for an uncanceled fetch over this Mac's own loopback to have answered: the
  // 200 test above answers in well under it.
  _ = await waitUntil(seconds: 2) { outcomes.anyFetched }
  #expect(!outcomes.anyFetched)
}

@MainActor
@Test
func aFetchCanceledWhileItsAnswerWaitsForTheMainThreadSaysNothing() async throws {
  let server = try LoopbackServer(reply: reply("200 OK", body: "{\"kind\":\"none\"}"))
  defer { server.stop() }
  let outcomes = Outcomes()
  let handle = try fetch(from: server, maxBytes: 1024, into: outcomes)
  // The main thread is held up, as on a loaded Mac, so the answer arrives and waits for it.
  usleep(1_000_000)
  handle.cancel()
  _ = await waitUntil(seconds: 1) { !outcomes.all.isEmpty }
  #expect(outcomes.all.isEmpty)
}
