import Foundation
import Testing

@testable import SpotifyCore

func makeCoordinatorTempLayout() throws -> (root: URL, paths: AdapterPaths) {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("spotify-coordinator-tests-\(UUID().uuidString)")
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
  let paths = AdapterPaths(home: root)
  return (root, paths)
}

final class FakeAutomationGate: AutomationGate, @unchecked Sendable {
  private let lock = NSLock()
  private var nextState: AutomationState
  private var recordedCalls: [Bool] = []

  init(state: AutomationState) {
    self.nextState = state
  }

  func setState(_ state: AutomationState) {
    lock.lock()
    defer { lock.unlock() }
    nextState = state
  }

  var calls: [Bool] {
    lock.lock()
    defer { lock.unlock() }
    return recordedCalls
  }

  func checkPermission(askUserIfNeeded: Bool) -> AutomationState {
    lock.lock()
    defer { lock.unlock() }
    recordedCalls.append(askUserIfNeeded)
    return nextState
  }
}

final class FakeAppleScriptReader: AppleScriptReader, @unchecked Sendable {
  private let lock = NSLock()
  private var replies: [Result<String, Error>]
  private var callCountValue = 0

  init(replies: [Result<String, Error>] = []) {
    self.replies = replies
  }

  func enqueue(_ reply: Result<String, Error>) {
    lock.lock()
    defer { lock.unlock() }
    replies.append(reply)
  }

  var callCount: Int {
    lock.lock()
    defer { lock.unlock() }
    return callCountValue
  }

  func readCurrentTrack() -> Result<String, Error> {
    lock.lock()
    defer { lock.unlock() }
    callCountValue += 1
    if replies.isEmpty {
      return .failure(AppleScriptReadError.emptyResult)
    }
    return replies.removeFirst()
  }
}

struct RecordedCoordinatorRequest: Sendable {
  let url: URL
  let headers: [String: String]
  let body: Data
}

actor RecordingHTTPClient: HTTPClient {
  private(set) var requests: [RecordedCoordinatorRequest] = []
  private let status: Int

  init(status: Int = 200) {
    self.status = status
  }

  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    requests.append(RecordedCoordinatorRequest(url: url, headers: headers, body: body))
    return .response(status: status, body: Data(#"{"status":"ok"}"#.utf8))
  }
}

func makeScriptReply(
  state: String = "playing",
  position: Double = 10.0,
  trackId: String = "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
  title: String = "Test Track",
  artist: String = "Test Artist",
  album: String = "Test Album",
  artworkUrl: String = "https://i.scdn.co/image/ab67616d0000b2731234567890abcdef"
) -> String {
  let fields = [
    state,
    String(position),
    trackId,
    title,
    artist,
    album,
    "",
    "180000",
    "1",
    "1",
    artworkUrl,
    "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
  ]
  return fields.joined(separator: AppleScriptParser.fieldSeparator)
}

func makePlayingNotice(
  state: String = "Playing",
  position: Double = 10.0,
  trackId: String = "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
  title: String = "Test Track",
  artist: String = "Test Artist"
) -> [AnyHashable: Any] {
  [
    "Player State": state,
    "Playback Position": position,
    "Track ID": trackId,
    "Name": title,
    "Artist": artist,
    "Album": "Test Album",
    "Duration": 180_000.0,
    "Track Number": 1,
    "Disc Number": 1,
  ]
}

@MainActor
struct CoordinatorFixture {
  let coordinator: Coordinator
  let gate: FakeAutomationGate
  let reader: FakeAppleScriptReader
  let client: RecordingHTTPClient
  let statusStore: StatusStore
  let sink: NetworkNowPlayingSink
}

func extractTrackMetadata(from body: Data) throws -> [String: Any] {
  let payload = try #require(
    try JSONSerialization.jsonObject(with: body) as? [String: Any]
  )
  let items = try #require(payload["payload"] as? [[String: Any]])
  return try #require(items[0]["track_metadata"] as? [String: Any])
}

func extractAdditionalInfo(from body: Data) throws -> [String: Any] {
  let meta = try extractTrackMetadata(from: body)
  return try #require(meta["additional_info"] as? [String: Any])
}

@MainActor
func makeCoordinatorFixture(
  paths: AdapterPaths,
  gateState: AutomationState,
  scriptReplies: [Result<String, Error>] = [],
  httpStatus: Int = 200
) -> CoordinatorFixture {
  let store = QueueStore(queueDir: paths.queueDir, refusedDir: paths.refusedDir)
  let client = RecordingHTTPClient(status: httpStatus)
  let storeURL = URL(string: "http://127.0.0.1:47831/1/submit-listens")!
  let relayURL = URL(string: "http://127.0.0.1:47832/1/submit-listens")!
  let drainer = QueueDrainer(
    store: store,
    client: client,
    submitURL: { storeURL },
    token: { "test-token" },
    clock: { Date(timeIntervalSince1970: 1_735_000_900.0) }
  )
  let sink = NetworkNowPlayingSink(
    client: client,
    relayURL: { relayURL },
    token: { "test-token" },
    version: "0.1.0",
    clock: { Date(timeIntervalSince1970: 1_735_000_800.0) }
  )
  let statusStore = StatusStore(statusFile: paths.statusFile)
  let gate = FakeAutomationGate(state: gateState)
  let reader = FakeAppleScriptReader(replies: scriptReplies)
  let coordinator = Coordinator(
    engine: Engine(newPlayId: { "12345678-1234-4123-8123-123456789abc" }),
    queueStore: store,
    queueDrainer: drainer,
    nowPlayingSink: sink,
    statusStore: statusStore,
    automationGate: gate,
    appleScriptReader: reader,
    version: "0.1.0"
  )
  return CoordinatorFixture(
    coordinator: coordinator,
    gate: gate,
    reader: reader,
    client: client,
    statusStore: statusStore,
    sink: sink
  )
}
