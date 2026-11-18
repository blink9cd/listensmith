import Foundation
import MonitorCore
import Testing

@testable import MonitorLive

/// What one live connection delivered: its chunks and its end.
@MainActor
private final class Delivery {
  var chunks = Data()
  var ended: String?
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

@MainActor
@Test(.timeLimit(.minutes(1)))
func aFrameFromTheStubArrivesThenTheEnd() async throws {
  let frame = "event: now\ndata: {\"state\":\"idle\"}\n\n"
  let reply =
    "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n" + frame
  let server = try LoopbackServer(reply: Data(reply.utf8))
  defer { server.stop() }
  let delivery = Delivery()
  let url = try #require(URL(string: "http://127.0.0.1:\(server.port)/events"))
  let handle = URLSessionEventSource().connect(
    to: url, onChunk: { delivery.chunks.append($0) }, onEnd: { delivery.ended = $0 })
  defer { handle.cancel() }
  #expect(await waitUntil(seconds: 10) { delivery.ended != nil })
  #expect(String(bytes: delivery.chunks, encoding: .utf8) == frame)
  #expect(delivery.ended == "the stream ended")
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func anErrorStatusEndsTheStream() async throws {
  let reply = "HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
  let server = try LoopbackServer(reply: Data(reply.utf8))
  defer { server.stop() }
  let delivery = Delivery()
  let url = try #require(URL(string: "http://127.0.0.1:\(server.port)/events"))
  let handle = URLSessionEventSource().connect(
    to: url, onChunk: { delivery.chunks.append($0) }, onEnd: { delivery.ended = $0 })
  defer { handle.cancel() }
  #expect(await waitUntil(seconds: 10) { delivery.ended != nil })
  #expect(delivery.chunks.isEmpty)
  #expect(delivery.ended == "the relay answered HTTP 503")
}
