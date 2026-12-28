import Foundation
import Testing

@testable import PodcastsCore

private struct StubSupplementError: Error {}

private struct RecordedSupplementRequest: Sendable {
  let url: URL
  let headers: [String: String]
  let body: Data
}

private final class BlockingSupplementClient: HTTPClient, @unchecked Sendable {
  private let lock = NSLock()
  private var continuations: [CheckedContinuation<HTTPResult, Never>] = []
  private var waiters: [CheckedContinuation<Void, Never>] = []
  private(set) var recordedRequests: [RecordedSupplementRequest] = []

  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    await withCheckedContinuation { continuation in
      lock.withLock {
        recordedRequests.append(RecordedSupplementRequest(url: url, headers: headers, body: body))
        continuations.append(continuation)
        if !waiters.isEmpty {
          waiters.removeFirst().resume()
        }
      }
    }
  }

  func waitForNextPost() async {
    await withCheckedContinuation { waiter in
      lock.withLock {
        if !continuations.isEmpty {
          waiter.resume()
        } else {
          waiters.append(waiter)
        }
      }
    }
  }

  func resumeNext(with result: HTTPResult) {
    let next: CheckedContinuation<HTTPResult, Never>? = lock.withLock {
      continuations.isEmpty ? nil : continuations.removeFirst()
    }
    next?.resume(returning: result)
  }
}

private final class FixedSupplementClient: HTTPClient, @unchecked Sendable {
  private let lock = NSLock()
  private var results: [HTTPResult]
  private(set) var callCount = 0

  init(_ results: [HTTPResult]) {
    self.results = results
  }

  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    lock.withLock {
      callCount += 1
      return results.isEmpty ? .response(status: 200, body: Data()) : results.removeFirst()
    }
  }
}

@Test func serializerEncodesExpectedContractJSONAndSkipsEmptyPayload() throws {
  let empty = SupplementPayload(playId: "11111111-2222-4333-8444-555555555555")
  #expect(empty.isEmpty)
  #expect(try SupplementSerializer.encode(empty) == nil)

  let emptyLines = SupplementPayload(
    playId: "11111111-2222-4333-8444-555555555555",
    transcript: TimedTranscript(lines: [])
  )
  #expect(emptyLines.isEmpty)
  #expect(try SupplementSerializer.encode(emptyLines) == nil)

  let sampleLine = TranscriptLine(
    ms: 1_200,
    end: 2_500,
    text: "Hello world.",
    words: [
      TranscriptWord(ms: 1_200, end: 1_600, text: "Hello", space: true),
      TranscriptWord(ms: 1_600, end: 2_500, text: "world.", space: false),
    ]
  )
  let transcript = TimedTranscript(lines: [sampleLine])
  let payload = SupplementPayload(
    playId: "AAAAAAAA-BBBB-4CCC-8DDD-EEEEEEEEEEEE",
    episodeNotes: "Episode summary.",
    showNotes: "Show summary.",
    transcript: transcript
  )
  let data = try #require(try SupplementSerializer.encode(payload))
  let obj = try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
  #expect(obj["play_id"] as? String == "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
  #expect(obj["episode_notes"] as? String == "Episode summary.")
  #expect(obj["show_notes"] as? String == "Show summary.")

  let lyrics = try #require(obj["lyrics"] as? [String: Any])
  #expect(lyrics["kind"] as? String == "timed")
  let lines = try #require(lyrics["lines"] as? [[String: Any]])
  #expect(lines.count == 1)
  #expect(lines[0]["ms"] as? Int == 1_200)
  #expect(lines[0]["end"] as? Int == 2_500)
  #expect(lines[0]["text"] as? String == "Hello world.")
  let words = try #require(lines[0]["words"] as? [[String: Any]])
  #expect(words.count == 2)
  #expect(words[0]["space"] == nil)
  #expect(words[1]["space"] as? Bool == false)
}

private func decodeJSONObject(_ data: Data) throws -> [String: Any] {
  try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
}

@Test func serializerDegradesGracefullyWhenExceedingMaxBytes() throws {
  let lines = (0..<20).map { index in
    TranscriptLine(
      ms: index * 1_000,
      end: (index + 1) * 1_000,
      text: "Line number \(index) with sample text.",
      words: [
        TranscriptWord(ms: index * 1_000, end: index * 1_000 + 400, text: "Line"),
        TranscriptWord(ms: index * 1_000 + 400, end: (index + 1) * 1_000, text: "number"),
      ]
    )
  }
  let payload = SupplementPayload(
    playId: "11111111-2222-4333-8444-555555555555",
    episodeNotes: "Short note.",
    transcript: TimedTranscript(lines: lines)
  )

  let fullData = try #require(try SupplementSerializer.encode(payload))
  let strippedCap = fullData.count - 100
  let strippedData = try #require(try SupplementSerializer.encode(payload, maxBytes: strippedCap))
  #expect(strippedData.count <= strippedCap)
  let strippedLines = try #require(
    (try decodeJSONObject(strippedData)["lyrics"] as? [String: Any])?["lines"] as? [[String: Any]]
  )
  #expect(strippedLines.count == 20 && strippedLines[0]["words"] == nil)

  let prefixCap = strippedData.count / 2
  let prefixData = try #require(try SupplementSerializer.encode(payload, maxBytes: prefixCap))
  #expect(prefixData.count <= prefixCap)
  let prefixLines = try #require(
    (try decodeJSONObject(prefixData)["lyrics"] as? [String: Any])?["lines"] as? [[String: Any]]
  )
  #expect(prefixLines.count > 0 && prefixLines.count < 20)

  let notesOnlyData = try #require(try SupplementSerializer.encode(payload, maxBytes: 120))
  let notesOnlyObj = try decodeJSONObject(notesOnlyData)
  #expect(notesOnlyObj["lyrics"] == nil)
  #expect(notesOnlyObj["episode_notes"] as? String == "Short note.")

  let transcriptOnly = SupplementPayload(
    playId: "11111111-2222-4333-8444-555555555555",
    transcript: TimedTranscript(lines: lines)
  )
  #expect(try SupplementSerializer.encode(transcriptOnly, maxBytes: 80) == nil)
  #expect(try SupplementSerializer.encode(payload, maxBytes: 10) == nil)
}

@Test func serializerRespectsIncludeWordsFalseAndClearLyrics() throws {
  let sampleLine = TranscriptLine(
    ms: 1_000,
    end: 2_000,
    text: "Hello world.",
    words: [
      TranscriptWord(ms: 1_000, end: 1_500, text: "Hello", space: true),
      TranscriptWord(ms: 1_500, end: 2_000, text: "world.", space: false),
    ]
  )
  let linesOnly = SupplementPayload(
    playId: "11111111-2222-4333-8444-555555555555",
    transcript: TimedTranscript(lines: [sampleLine]),
    includeWords: false
  )
  let linesOnlyData = try #require(try SupplementSerializer.encode(linesOnly))
  let linesOnlyObj = try decodeJSONObject(linesOnlyData)
  let lyrics = try #require(linesOnlyObj["lyrics"] as? [String: Any])
  #expect(lyrics["kind"] as? String == "timed")
  let encodedLines = try #require(lyrics["lines"] as? [[String: Any]])
  #expect(encodedLines.count == 1)
  #expect(encodedLines[0]["text"] as? String == "Hello world.")
  #expect(encodedLines[0]["words"] == nil)

  let clearedOnly = SupplementPayload(
    playId: "11111111-2222-4333-8444-555555555555",
    clearLyrics: true
  )
  #expect(!clearedOnly.isEmpty)
  let clearedData = try #require(try SupplementSerializer.encode(clearedOnly))
  let clearedObj = try decodeJSONObject(clearedData)
  let clearedLyrics = try #require(clearedObj["lyrics"] as? [String: Any])
  #expect(clearedLyrics["kind"] as? String == "none")
  #expect(clearedLyrics.count == 1)
}

@Test @MainActor func supplementSinkCoalescesAndHandlesErrors() async {
  let supplementURL = URL(string: "http://127.0.0.1:47832/1/now-playing-supplement")!
  let blocking = BlockingSupplementClient()
  let fixedDate = Date(timeIntervalSince1970: 1_750_000_500)
  let sink = NetworkSupplementSink(
    client: blocking,
    relayURL: { supplementURL },
    token: { "secret-token" },
    clock: { fixedDate }
  )

  let first = SupplementPayload(
    playId: "11111111-2222-4333-8444-555555555555",
    episodeNotes: "First"
  )
  let dropped = SupplementPayload(
    playId: "11111111-2222-4333-8444-555555555555",
    episodeNotes: "Dropped"
  )
  let latest = SupplementPayload(
    playId: "11111111-2222-4333-8444-555555555555",
    episodeNotes: "Latest"
  )

  sink.publish(first)
  await blocking.waitForNextPost()
  sink.publish(dropped)
  sink.publish(latest)
  blocking.resumeNext(with: .response(status: 200, body: Data()))
  await blocking.waitForNextPost()
  blocking.resumeNext(with: .response(status: 503, body: Data()))
  await sink.waitUntilIdle()

  #expect(blocking.recordedRequests.count == 2)
  #expect(blocking.recordedRequests[0].headers["Authorization"] == "Token secret-token")
  #expect(blocking.recordedRequests[0].headers["Content-Type"] == "application/json")
  #expect(sink.lastOkAt == fixedDate)
  #expect(sink.lastError == "relay answered 503")
}

@Test @MainActor func supplementSinkHandlesEmptyNonLoopbackPrepAndTransportErrors() async {
  let supplementURL = URL(string: "http://127.0.0.1:47832/1/now-playing-supplement")!
  let client = FixedSupplementClient([
    .failed(reason: "connection refused"),
    .response(status: 200, body: Data()),
  ])
  let sink = NetworkSupplementSink(
    client: client,
    relayURL: { supplementURL },
    token: { "t" }
  )

  // Empty payload is skipped without calling HTTPClient.
  sink.publish(SupplementPayload(playId: "11111111-2222-4333-8444-555555555555"))
  await sink.waitUntilIdle()
  #expect(client.callCount == 0)

  let valid = SupplementPayload(
    playId: "11111111-2222-4333-8444-555555555555",
    showNotes: "Show description"
  )
  sink.publish(valid)
  await sink.waitUntilIdle()
  #expect(sink.lastError == "relay unreachable: connection refused")

  sink.publish(valid)
  await sink.waitUntilIdle()
  #expect(sink.lastError == nil)
  #expect(sink.lastOkAt != nil)

  let unused = FixedSupplementClient([])
  let badHost = NetworkSupplementSink(
    client: unused,
    relayURL: { URL(string: "https://example.invalid/1/now-playing-supplement")! },
    token: { "t" }
  )
  badHost.publish(valid)
  await badHost.waitUntilIdle()
  #expect(badHost.lastError == "non-loopback relay url refused")
  #expect(unused.callCount == 0)

  let prepFail = NetworkSupplementSink(
    client: unused,
    relayURL: { throw StubSupplementError() },
    token: { "t" }
  )
  prepFail.publish(valid)
  await prepFail.waitUntilIdle()
  #expect(prepFail.lastError == "relay supplement preparation failed")
}
