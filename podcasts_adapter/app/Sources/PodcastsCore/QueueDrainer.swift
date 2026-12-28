import Foundation

/// Outcome of a single `QueueDrainer.drain()` pass.
public enum DrainOutcome: Equatable, Sendable {
  /// Every queued record was either accepted (`200`) or moved to `refused/` (`400`/`413`).
  case drained
  /// Delivery stopped on a transient error or misconfiguration; remaining records stay queued.
  case stopped(error: String)
  /// Nothing was sent (queue empty, backoff active, or another drain already running).
  case idle
}

/// Drains queued `single` listens to the local Listensmith store on `127.0.0.1`.
///
/// Delivery semantics:
/// - `200`: delete file from `queue/`, reset backoff, continue.
/// - `400` / `413`: move file to `refused/` with `.why.json` sidecar, reset backoff, continue.
/// - `401` / `503` / other non-200 / transport error: stop the batch immediately and advance
///   through `backoffSeconds` (`[5, 15, 60, 300]`).
@MainActor
public final class QueueDrainer {
  /// Backoff waits (seconds) after 1, 2, 3, and 4+ consecutive transient failures.
  public static let backoffSeconds: [TimeInterval] = [5, 15, 60, 300]
  /// Default per-request HTTP timeout in seconds.
  public static let defaultTimeout: TimeInterval = LoopbackHTTPClient.defaultTimeout

  private static let statusAccepted = 200
  private static let refusalStatuses: Set<Int> = [400, 413]
  private static let statusTokenRefused = 401
  private static let statusUnavailable = 503

  private let store: QueueStore
  private let client: any HTTPClient
  private let submitURL: @Sendable () throws -> URL
  private let token: @Sendable () throws -> String
  private let clock: @Sendable () -> Date
  private let timeout: TimeInterval

  private var isDraining = false

  /// Current failure count indexing into `backoffSeconds` (`0` when healthy).
  public private(set) var backoffIndex: Int = 0
  /// Earliest time the next drain attempt may send while backing off; `nil` when healthy.
  public private(set) var nextAttemptAt: Date?
  /// Human-readable description of the most recent failure; `nil` after a handled response.
  public private(set) var lastError: String?
  /// Timestamp of the last `200` acceptance from the store.
  public private(set) var lastSentAt: Date?

  public init(
    store: QueueStore,
    client: any HTTPClient,
    submitURL: @escaping @Sendable () throws -> URL,
    token: @escaping @Sendable () throws -> String,
    clock: @escaping @Sendable () -> Date = { Date() },
    timeout: TimeInterval = defaultTimeout
  ) {
    self.store = store
    self.client = client
    self.submitURL = submitURL
    self.token = token
    self.clock = clock
    self.timeout = timeout
  }

  /// Sends pending queue files in sorted order until empty or a transient error stops the batch.
  public func drain() async -> DrainOutcome {
    guard !isDraining else { return .idle }
    isDraining = true
    defer { isDraining = false }

    if let next = nextAttemptAt, clock() < next {
      return .idle
    }
    nextAttemptAt = nil

    let files: [URL]
    do {
      files = try store.pending()
    } catch {
      return stop("queue unreadable", backOff: false)
    }
    guard !files.isEmpty else { return .idle }

    let requestConfig: (url: URL, headers: [String: String])
    switch loadRequestConfig() {
    case .success(let loaded):
      requestConfig = loaded
    case .failure(let error):
      return stop(error.message, backOff: false)
    }

    for file in files {
      let outcome = await drainFile(
        file,
        url: requestConfig.url,
        headers: requestConfig.headers
      )
      if let outcome {
        return outcome
      }
    }
    return .drained
  }

  private func loadRequestConfig() -> Result<
    (url: URL, headers: [String: String]), DrainConfigError
  > {
    do {
      let url = try submitURL()
      guard LoopbackValidator.isLoopback(url) else {
        return .failure(DrainConfigError(message: "non-loopback store url refused"))
      }
      let secret = try token()
      let headers = [
        "Authorization": "Token \(secret)",
        "Content-Type": "application/json",
      ]
      return .success((url, headers))
    } catch {
      return .failure(DrainConfigError(message: "config or token unreadable"))
    }
  }

  private func drainFile(
    _ file: URL,
    url: URL,
    headers: [String: String]
  ) async -> DrainOutcome? {
    let body: Data
    do {
      body = try store.read(file)
    } catch QueueStoreError.recordTooLarge {
      do {
        try store.refuse(
          file,
          status: 413,
          body: Data(#"{"findings":["record larger than maxRecordBytes"]}"#.utf8)
        )
      } catch {
        return stop("queue unwritable", backOff: false)
      }
      return nil
    } catch {
      return stop("queue unreadable", backOff: false)
    }

    let result = await client.post(url: url, headers: headers, body: body, timeout: timeout)
    if let failure = settle(file: file, result: result) {
      return stop(failure, backOff: true)
    }
    return nil
  }

  private func settle(file: URL, result: HTTPResult) -> String? {
    let status: Int
    let body: Data
    switch result {
    case .response(let responseStatus, let responseBody):
      status = responseStatus
      body = responseBody
    case .failed(let reason):
      return "store unreachable: \(reason)"
    }

    do {
      switch status {
      case Self.statusAccepted:
        try store.remove(file)
        lastSentAt = clock()
      case _ where Self.refusalStatuses.contains(status):
        try store.refuse(file, status: status, body: body)
      case Self.statusTokenRefused:
        return "token refused"
      case Self.statusUnavailable:
        return "store unavailable"
      default:
        return "store answered \(status)"
      }
    } catch {
      return "queue unwritable"
    }

    backoffIndex = 0
    nextAttemptAt = nil
    lastError = nil
    return nil
  }

  private func stop(_ message: String, backOff: Bool) -> DrainOutcome {
    lastError = message
    if backOff {
      let idx = min(backoffIndex, Self.backoffSeconds.count - 1)
      let delay = Self.backoffSeconds[idx]
      backoffIndex = min(backoffIndex + 1, Self.backoffSeconds.count)
      nextAttemptAt = clock().addingTimeInterval(delay)
    }
    return .stopped(error: message)
  }
}

private struct DrainConfigError: Error {
  let message: String
}
