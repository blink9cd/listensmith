import Foundation

#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

/// Outcome of a single HTTP POST request to a local Listensmith service.
public enum HTTPResult: Sendable, Equatable {
  /// The server responded with an HTTP status code and capped response body.
  case response(status: Int, body: Data)
  /// The request failed before an HTTP response arrived (connection refused, timeout, etc.).
  case failed(reason: String)
}

/// Minimal HTTP POST abstraction so `QueueDrainer` and `NetworkNowPlayingSink` can be tested
/// hermetically with fake clients and zero real network I/O.
public protocol HTTPClient: Sendable {
  /// Sends a POST request with `headers`, `body`, and a per-call `timeout` in seconds.
  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult
}

/// Validates that a destination URL targets loopback `127.0.0.1` over HTTP/HTTPS.
public enum LoopbackValidator {
  /// Returns `true` only when `url` targets literal `127.0.0.1`.
  public static func isLoopback(_ url: URL) -> Bool {
    guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else {
      return false
    }
    return url.host == "127.0.0.1"
  }
}

/// `URLSession`-backed `HTTPClient` restricted strictly to `127.0.0.1`.
///
/// Refuses redirects, disables caches, cookies, credentials, and system proxies on macOS,
/// enforces a per-call timeout (`defaultTimeout = 5.0` seconds), and caps the returned response
/// body at `maxBodyBytes`.
public final class LoopbackHTTPClient: HTTPClient, @unchecked Sendable {
  /// Default per-request HTTP timeout in seconds.
  public static let defaultTimeout: TimeInterval = 5.0
  /// Maximum response body bytes retained from a local service reply.
  public static let maxBodyBytes = 64 * 1024

  private let redirectRefuser = RedirectRefuser()

  public init() {}

  public func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval = defaultTimeout
  ) async -> HTTPResult {
    guard LoopbackValidator.isLoopback(url) else {
      return .failed(reason: "non-loopback host refused")
    }  // coverage: ignore: URLSession seam
    return await performLoopbackPost(
      url: url,
      headers: headers,
      body: body,
      timeout: timeout
    )
  }

  /// Collects at most `limit` bytes from an async byte sequence without buffering past the cap.
  static func collect<Bytes: AsyncSequence>(_ bytes: Bytes, limit: Int) async throws -> Data
  where Bytes.Element == UInt8 {
    guard limit > 0 else { return Data() }
    var data = Data()
    for try await byte in bytes {
      data.append(byte)
      if data.count >= limit { break }
    }
    return data
  }

  /// Translates an HTTP `URLResponse` and already-bounded `body` into an `HTTPResult`.
  static func handleResponse(_ response: URLResponse, body: Data) -> HTTPResult {
    guard let http = response as? HTTPURLResponse else {
      return .failed(reason: "not an HTTP response")
    }
    return .response(status: http.statusCode, body: body)
  }

  private func performLoopbackPost(  // coverage: ignore: URLSession seam
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    let config = Self.makeConfiguration(timeout: timeout)
    let session = URLSession(configuration: config, delegate: redirectRefuser, delegateQueue: nil)
    defer { session.invalidateAndCancel() }

    var request = URLRequest(
      url: url,
      cachePolicy: .reloadIgnoringLocalCacheData,
      timeoutInterval: timeout
    )
    request.httpMethod = "POST"
    request.httpBody = body
    for (name, value) in headers {
      request.setValue(value, forHTTPHeaderField: name)
    }

    #if canImport(Darwin)
      do {
        let (bytes, response) = try await session.bytes(for: request)
        let responseBody = try await Self.collect(bytes, limit: Self.maxBodyBytes)
        return Self.handleResponse(response, body: responseBody)
      } catch {
        return .failed(reason: Self.sanitizedReason(for: error))
      }
    #else
      return await withCheckedContinuation { continuation in
        let task = session.dataTask(with: request) {
          data, response, error in
          if let error {
            continuation.resume(returning: .failed(reason: Self.sanitizedReason(for: error)))
            return
          }
          guard let response else {
            continuation.resume(returning: .failed(reason: "not an HTTP response"))
            return
          }
          let rawBody = data ?? Data()
          let capped =
            rawBody.count > Self.maxBodyBytes ? rawBody.prefix(Self.maxBodyBytes) : rawBody
          continuation.resume(returning: Self.handleResponse(response, body: Data(capped)))
        }
        task.resume()
      }
    #endif
  }

  private static func makeConfiguration(  // coverage: ignore: URLSession config
    timeout: TimeInterval
  ) -> URLSessionConfiguration {
    let config = URLSessionConfiguration.ephemeral
    config.timeoutIntervalForRequest = timeout
    config.timeoutIntervalForResource = timeout
    config.urlCache = nil
    config.httpCookieStorage = nil
    config.httpShouldSetCookies = false
    config.urlCredentialStorage = nil
    config.requestCachePolicy = .reloadIgnoringLocalCacheData
    #if os(macOS)
      config.waitsForConnectivity = false
      config.connectionProxyDictionary = [
        kCFNetworkProxiesHTTPEnable as String: false,
        kCFNetworkProxiesHTTPSEnable as String: false,
        kCFNetworkProxiesSOCKSEnable as String: false,
        kCFNetworkProxiesProxyAutoConfigEnable as String: false,
        kCFNetworkProxiesProxyAutoDiscoveryEnable as String: false,
      ]
    #endif
    return config
  }

  static func sanitizedReason(for error: any Error) -> String {
    if let urlError = error as? URLError {
      return "URL error \(urlError.code.rawValue)"
    }
    return "transport error"
  }
}

/// Refuses all HTTP redirects so the Authorization token can never leave `127.0.0.1`.
private final class RedirectRefuser: NSObject, URLSessionTaskDelegate, Sendable {
  func urlSession(  // coverage: ignore: URLSession redirect delegate
    _ session: URLSession,
    task: URLSessionTask,
    willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest,
    completionHandler: @escaping (URLRequest?) -> Void
  ) {
    completionHandler(nil)
  }
}
