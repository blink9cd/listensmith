import Foundation

/// Episode notes, show description, and optional timed or untimed transcript for one `play_id`.
public struct SupplementPayload: Equatable, Sendable {
  public let playId: String
  public let episodeNotes: String?
  public let showNotes: String?
  public let transcript: TimedTranscript?
  public let untimedTranscript: String?
  public let includeWords: Bool
  public let clearLyrics: Bool

  /// `true` when none of `episodeNotes`, `showNotes`, `transcript`, `untimedTranscript`,
  /// or `clearLyrics` is present and non-empty.
  public var isEmpty: Bool {
    episodeNotes == nil && showNotes == nil && (transcript?.lines.isEmpty ?? true)
      && (untimedTranscript?.isEmpty ?? true) && !clearLyrics
  }

  public init(
    playId: String,
    episodeNotes: String? = nil,
    showNotes: String? = nil,
    transcript: TimedTranscript? = nil,
    untimedTranscript: String? = nil,
    includeWords: Bool = true,
    clearLyrics: Bool = false
  ) {
    self.playId = playId
    self.episodeNotes = episodeNotes
    self.showNotes = showNotes
    self.transcript = transcript
    self.untimedTranscript = untimedTranscript
    self.includeWords = includeWords
    self.clearLyrics = clearLyrics
  }
}

/// Serializes `SupplementPayload` to `POST /1/now-playing-supplement` JSON bounded to `maxBytes`.
public enum SupplementSerializer {
  /// Maximum HTTP body size accepted by `relay` (2 MiB).
  public static let maxBodyBytes = 2 * 1024 * 1024

  private enum EncodedLyrics {
    case timed(lines: [TranscriptLine], includeWords: Bool)
    case untimed(String)
    case cleared
  }

  /// Encodes `payload` into deterministic UTF-8 JSON fitting within `maxBytes`, or `nil` when
  /// `payload.isEmpty` or nothing fits within `maxBytes`.
  ///
  /// When the full payload exceeds `maxBytes`:
  /// 1. Retries with word timings stripped from all lines.
  /// 2. Binary-searches the largest prefix of lines that fits.
  /// 3. Falls back to omitting `lyrics` (returning `nil` if no notes remain).
  public static func encode(
    _ payload: SupplementPayload,
    maxBytes: Int = maxBodyBytes
  ) throws -> Data? {
    guard !payload.isEmpty else {
      return nil
    }

    let initialLyrics = initialLyricsContent(for: payload)
    let fullData = try serialize(payload: payload, lyrics: initialLyrics)
    if fullData.count <= maxBytes {
      return fullData
    }

    if let lines = payload.transcript?.lines, !lines.isEmpty {
      let strippedData = try serialize(
        payload: payload,
        lyrics: .timed(lines: lines, includeWords: false)
      )
      if strippedData.count <= maxBytes {
        return strippedData
      }

      if let prefixData = try fitLinePrefix(payload: payload, lines: lines, maxBytes: maxBytes) {
        return prefixData
      }
    }

    guard payload.episodeNotes != nil || payload.showNotes != nil else {
      return nil
    }
    let notesOnly = try serialize(payload: payload, lyrics: nil)
    return notesOnly.count <= maxBytes ? notesOnly : nil
  }

  private static func initialLyricsContent(for payload: SupplementPayload) -> EncodedLyrics? {
    if payload.clearLyrics {
      return .cleared
    }
    if let lines = payload.transcript?.lines, !lines.isEmpty {
      return .timed(lines: lines, includeWords: payload.includeWords)
    }
    if let untimed = payload.untimedTranscript, !untimed.isEmpty {
      return .untimed(untimed)
    }
    return nil
  }

  private static func fitLinePrefix(
    payload: SupplementPayload,
    lines: [TranscriptLine],
    maxBytes: Int
  ) throws -> Data? {
    var low = 1
    var high = lines.count - 1
    var best: Data?
    while low <= high {
      let mid = (low + high) / 2
      let candidate = try serialize(
        payload: payload,
        lyrics: .timed(lines: Array(lines.prefix(mid)), includeWords: false)
      )
      if candidate.count <= maxBytes {
        best = candidate
        low = mid + 1
      } else {
        high = mid - 1
      }
    }
    return best
  }

  private static func serialize(
    payload: SupplementPayload,
    lyrics: EncodedLyrics?
  ) throws -> Data {
    var body: [String: Any] = ["play_id": payload.playId.lowercased()]
    if let episodeNotes = payload.episodeNotes {
      body["episode_notes"] = episodeNotes
    }
    if let showNotes = payload.showNotes {
      body["show_notes"] = showNotes
    }
    switch lyrics {
    case .timed(let lines, let includeWords):
      body["lyrics"] = [
        "kind": "timed",
        "lines": lines.map { encodeLine($0, includeWords: includeWords) },
      ]
    case .untimed(let text):
      body["lyrics"] = [
        "kind": "untimed",
        "text": text,
      ]
    case .cleared:
      body["lyrics"] = ["kind": "none"]
    case nil:
      break
    }
    return try JSONSerialization.data(withJSONObject: body, options: [.sortedKeys])
  }

  private static func encodeLine(_ line: TranscriptLine, includeWords: Bool) -> [String: Any] {
    var dict: [String: Any] = [
      "ms": line.ms,
      "text": line.text,
    ]
    if let end = line.end {
      dict["end"] = end
    }
    if includeWords && !line.words.isEmpty {
      dict["words"] = line.words.map(encodeWord)
    }
    return dict
  }

  private static func encodeWord(_ word: TranscriptWord) -> [String: Any] {
    var dict: [String: Any] = [
      "ms": word.ms,
      "text": word.text,
    ]
    if let end = word.end {
      dict["end"] = end
    }
    if !word.space {
      dict["space"] = false
    }
    return dict
  }
}

/// Coalescing fire-and-forget sink delivering `SupplementPayload` updates to `relay` (`127.0.0.1`).
///
/// Guarantees at most 1 in-flight POST and 1 waiting slot; never writes to disk and never retries
/// failed sends.
@MainActor
public final class NetworkSupplementSink {
  /// Per-request HTTP timeout in seconds.
  public static let timeout: TimeInterval = 5.0

  private static let statusAccepted = 200

  private let client: any HTTPClient
  private let relayURL: @Sendable () throws -> URL
  private let token: @Sendable () throws -> String
  private let clock: @Sendable () -> Date

  private var waiting: SupplementPayload?
  /// Active background send task while a request is in flight; `nil` when idle.
  public private(set) var sendingTask: Task<Void, Never>?
  /// Timestamp of the last `200` reply from the relay.
  public private(set) var lastOkAt: Date?
  /// Most recent delivery failure reason, cleared on the next `200` reply.
  public private(set) var lastError: String?

  public init(
    client: any HTTPClient,
    relayURL: @escaping @Sendable () throws -> URL,
    token: @escaping @Sendable () throws -> String,
    clock: @escaping @Sendable () -> Date = { Date() }
  ) {
    self.client = client
    self.relayURL = relayURL
    self.token = token
    self.clock = clock
  }

  /// Publishes `payload`, sending immediately when idle or replacing the single waiting slot.
  public func publish(_ payload: SupplementPayload) {
    waiting = payload
    guard sendingTask == nil else { return }
    sendingTask = Task { [weak self] in
      await self?.drainLoop()
    }
  }

  /// Suspends until the current in-flight request and any waiting slot have completed.
  public func waitUntilIdle() async {
    while let task = sendingTask {
      await task.value
    }
  }

  private func drainLoop() async {
    while let payload = waiting {
      waiting = nil
      await send(payload)
    }
    sendingTask = nil
  }

  private func send(_ payload: SupplementPayload) async {
    let url: URL
    let secret: String
    let encoded: Data?
    do {
      url = try relayURL()
      guard LoopbackValidator.isLoopback(url) else {
        lastError = "non-loopback relay url refused"
        return
      }
      secret = try token()
      encoded = try SupplementSerializer.encode(payload)
    } catch {
      lastError = "relay supplement preparation failed"
      return
    }

    guard let body = encoded else {
      return
    }

    let headers = [
      "Authorization": "Token \(secret)",
      "Content-Type": "application/json",
    ]
    let result = await client.post(url: url, headers: headers, body: body, timeout: Self.timeout)
    switch result {
    case .response(let status, _) where status == Self.statusAccepted:
      lastOkAt = clock()
      lastError = nil
    case .response(let status, _):
      lastError = "relay answered \(status)"
    case .failed(let reason):
      lastError = "relay unreachable: \(reason)"
    }
  }
}
