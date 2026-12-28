import Foundation

/// Coalescing fire-and-forget sink delivering `playing_now` events to the local relay (`127.0.0.1`).
///
/// Guarantees:
/// - At most **1 in-flight** POST and **1 waiting** slot; any newer event published while a
///   request is in flight overwrites the waiting slot.
/// - Never writes to disk and never retries failed sends; the next track change or heartbeat
///   publishes a fresh snapshot.
/// - Per-call timeout is `timeout` (`2.0` seconds).
@MainActor
public final class NetworkNowPlayingSink {
  /// Per-request HTTP timeout in seconds.
  public static let timeout: TimeInterval = 2.0

  private static let statusAccepted = 200

  private let client: any HTTPClient
  private let relayURL: @Sendable () throws -> URL
  private let token: @Sendable () throws -> String
  private let version: String
  private let deviceIdentity: @Sendable () -> DeviceIdentity
  private let clock: @Sendable () -> Date

  private var waiting: NowPlayingEvent?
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
    version: String,
    deviceIdentity: @escaping @Sendable () -> DeviceIdentity = { DeviceIdentity() },
    clock: @escaping @Sendable () -> Date = { Date() }
  ) {
    self.client = client
    self.relayURL = relayURL
    self.token = token
    self.version = version
    self.deviceIdentity = deviceIdentity
    self.clock = clock
  }

  /// Publishes `event`, sending immediately when idle or replacing the single waiting slot
  /// while another request is in flight.
  public func publish(_ event: NowPlayingEvent) {
    waiting = event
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
    while let event = waiting {
      waiting = nil
      await send(event)
    }
    sendingTask = nil
  }

  private func send(_ event: NowPlayingEvent) async {
    let url: URL
    let secret: String
    let body: Data
    do {
      url = try relayURL()
      guard LoopbackValidator.isLoopback(url) else {
        lastError = "non-loopback relay url refused"
        return
      }
      secret = try token()
      let identity = deviceIdentity()
      let record = RecordBuilder.playingNow(
        event,
        version: version,
        device: identity.device,
        deviceType: identity.deviceType
      )
      body = try RecordBuilder.jsonData(record)
    } catch {
      lastError = "relay request preparation failed"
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
