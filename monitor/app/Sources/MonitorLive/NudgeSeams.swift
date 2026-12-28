// The lyrics nudge's two live seams: the POST over URLSession and the store's token file.
//
// Excluded from coverage as a real-host seam: each only hands work to URLSession or to the
// file system calls. Building the request, reading the answer, and the token file's rules
// are MonitorCore's `LyricsNudger` and `TokenFile`, tested there; `NudgeSeamsSmokeTests`
// proves both seams at a stub server on 127.0.0.1 and in a throwaway folder.
import Foundation
import MonitorCore

import protocol MenubarKitCore.Cancellable

/// `HTTPPoster` over its own ephemeral URLSession: no proxies, no redirects, no cache, no
/// cookies, no credential store, a timeout on each request, and the answer read only up to the
/// byte cap. Matches `LoopbackTransport` so the store token can only reach the loopback address
/// it was sent to.
@MainActor
public final class URLSessionPoster: HTTPPoster {
  /// Default per-request timeout in seconds (matching `LoopbackTransport.defaultTimeout`).
  static let defaultRequestTimeoutSeconds: TimeInterval = 10
  /// Whole-request ceiling in seconds so a slow loopback peer cannot hold a slot indefinitely.
  static let resourceTimeoutSeconds: TimeInterval = 30

  /// One process-wide hardened ephemeral session shared across posters so a temporary
  /// `URLSessionPoster()` never leaks a delegate or invalidates before its detached task starts.
  private static let sharedSession = URLSession(
    configuration: makeConfiguration(), delegate: RedirectRefuser(), delegateQueue: nil)

  private let session: URLSession

  /// Build an ephemeral configuration with every system proxy, cache, cookie, and credential
  /// store disabled (matching `LoopbackTransport.makeConfiguration`).
  static func makeConfiguration() -> URLSessionConfiguration {
    let configuration = URLSessionConfiguration.ephemeral
    // A non-nil dictionary replaces the system's proxy settings; each kind is turned off.
    configuration.connectionProxyDictionary = [
      kCFNetworkProxiesHTTPEnable as String: false,
      kCFNetworkProxiesHTTPSEnable as String: false,
      kCFNetworkProxiesSOCKSEnable as String: false,
      kCFNetworkProxiesProxyAutoConfigEnable as String: false,
      kCFNetworkProxiesProxyAutoDiscoveryEnable as String: false,
    ]
    configuration.timeoutIntervalForRequest = defaultRequestTimeoutSeconds
    configuration.timeoutIntervalForResource = resourceTimeoutSeconds
    configuration.waitsForConnectivity = false
    configuration.urlCache = nil
    configuration.httpCookieStorage = nil
    configuration.httpShouldSetCookies = false
    configuration.urlCredentialStorage = nil
    configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
    return configuration
  }

  /// A poster on the hardened ephemeral session that refuses every redirect.
  public init() {
    session = Self.sharedSession
  }

  /// Post `request` off the main thread, then call `done` on the main actor unless canceled.
  public func post(
    _ request: PostRequest, done: @escaping @MainActor @Sendable (FetchOutcome) -> Void
  ) -> any Cancellable {
    let session = session
    var urlRequest = URLRequest(
      url: request.url, cachePolicy: .reloadIgnoringLocalCacheData,
      timeoutInterval: request.timeoutSeconds)
    urlRequest.httpMethod = "POST"
    urlRequest.httpBody = request.body
    for (name, value) in request.headers {
      urlRequest.setValue(value, forHTTPHeaderField: name)
    }
    let built = urlRequest
    let maxBytes = request.maxBytes
    let task = Task.detached {
      let outcome = await BoundedRead.body(of: built, session: session, maxBytes: maxBytes)
      // Checked on the main actor, where the handle is canceled, so no cancel can fall between.
      await MainActor.run {
        guard (try? Task.checkCancellation()) != nil else { return }
        done(outcome)
      }
    }
    return TaskHandle(task: task)
  }
}

/// Refuses every HTTP redirect so a 3xx response never forwards the Authorization token.
private final class RedirectRefuser: NSObject, URLSessionTaskDelegate, Sendable {
  func urlSession(
    _ session: URLSession, task: URLSessionTask,
    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest
  ) async -> URLRequest? {
    nil
  }
}

/// `TokenReader` over the store's token file, read as the store reads it: opened without
/// following a symlink or blocking on a FIFO, then the open descriptor itself checked, so
/// the file checked is the file read. A refusal names the rule, never the content.
@MainActor
public final class TokenFileReader: TokenReader {
  private let file: URL

  /// A reader of the token file at `file`.
  public init(file: URL) {
    self.file = file
  }

  /// The token the file holds now, or the rule it breaks.
  public func readToken() -> TokenRead {
    let descriptor = open(file.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard descriptor >= 0 else {
      return .refused(errno == ELOOP ? "must not be a symlink" : "cannot be opened")
    }
    defer { close(descriptor) }
    var info = stat()
    guard fstat(descriptor, &info) == 0 else { return .refused("cannot be examined") }
    if let rule = TokenFile.refusal(
      isRegularFile: info.st_mode & S_IFMT == S_IFREG, ownerID: info.st_uid, userID: getuid(),
      permissions: UInt16(info.st_mode & ~S_IFMT))
    {
      return .refused(rule)
    }
    // One byte past the cap tells a file over it from one exactly at it.
    var buffer = [UInt8](repeating: 0, count: TokenFile.maxBytes + 1)
    var totalRead = 0
    while totalRead < buffer.count {
      let remaining = buffer.count - totalRead
      let chunk = buffer.withUnsafeMutableBytes { rawBuffer -> Int in
        guard let base = rawBuffer.baseAddress else { return -1 }
        return read(descriptor, base.advanced(by: totalRead), remaining)
      }
      if chunk == 0 {
        break
      }
      if chunk < 0 {
        if errno == EINTR {
          continue
        }
        return .refused("does not hold a token")
      }
      totalRead += chunk
    }
    guard let token = TokenFile.token(in: Data(buffer[0..<totalRead])) else {
      return .refused("does not hold a token")
    }
    return .token(token)
  }
}
