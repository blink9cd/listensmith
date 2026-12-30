// The one capped HTTP read the live layer's fetches share: the lyrics and the cover.
//
// Excluded from coverage as a real-host seam: it only hands the request to URLSession and
// counts the bytes. `LyricsFetchSmokeTests` and `CoverLoaderSmokeTests` prove the cap at a
// stub server on 127.0.0.1, with and without a stated length.
import Foundation
import MonitorCore

/// Reads an answer's body up to a byte cap, and no further, and builds the shared hardened
/// loopback `URLSessionConfiguration`.
enum BoundedRead {
  /// Default per-request timeout in seconds for loopback HTTP calls.
  static let defaultRequestTimeoutSeconds: TimeInterval = 10
  /// Default whole-request ceiling in seconds for bounded loopback HTTP calls.
  static let defaultResourceTimeoutSeconds: TimeInterval = 30

  /// Build an ephemeral configuration with every system proxy, cache, cookie, and credential
  /// store disabled, so loopback traffic cannot be diverted through a proxy or cached on disk.
  /// Pass `resourceTimeout: nil` for long-lived streams (such as SSE).
  nonisolated static func makeLoopbackConfiguration(
    requestTimeout: TimeInterval = defaultRequestTimeoutSeconds,
    resourceTimeout: TimeInterval? = defaultResourceTimeoutSeconds
  ) -> URLSessionConfiguration {
    let configuration = URLSessionConfiguration.ephemeral
    // A non-nil dictionary replaces the system's proxy settings; each kind is turned off.
    configuration.connectionProxyDictionary = [
      kCFNetworkProxiesHTTPEnable as String: false,
      kCFNetworkProxiesHTTPSEnable as String: false,
      kCFNetworkProxiesSOCKSEnable as String: false,
      kCFNetworkProxiesProxyAutoConfigEnable as String: false,
      kCFNetworkProxiesProxyAutoDiscoveryEnable as String: false,
    ]
    configuration.timeoutIntervalForRequest = requestTimeout
    if let resourceTimeout {
      configuration.timeoutIntervalForResource = resourceTimeout
    }
    configuration.waitsForConnectivity = false
    configuration.urlCache = nil
    configuration.httpCookieStorage = nil
    configuration.httpShouldSetCookies = false
    configuration.urlCredentialStorage = nil
    configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
    return configuration
  }

  /// `request`'s body when the answer is a 200 of at most `maxBytes`, else why not. A
  /// stated length over the cap is refused unread, and the body is read a byte at a time,
  /// so an oversized one of unstated length stops at the cap, never buffered whole.
  nonisolated static func body(
    of request: URLRequest, session: URLSession, maxBytes: Int
  ) async -> FetchOutcome {
    do {
      let (bytes, response) = try await session.bytes(for: request)
      let status = (response as? HTTPURLResponse)?.statusCode ?? 0
      guard status == 200 else { return .failed("the relay answered HTTP \(status)") }
      let tooLarge = FetchOutcome.failed("the answer is over \(maxBytes) bytes")
      guard response.expectedContentLength <= Int64(maxBytes) else { return tooLarge }
      var body = Data()
      for try await byte in bytes {
        body.append(byte)
        if body.count > maxBytes { return tooLarge }
      }
      return .fetched(body)
    } catch {
      return .failed(error.localizedDescription)
    }
  }
}
