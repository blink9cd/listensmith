// The lyrics nudge's two live seams: the POST over URLSession and the store's token file.
//
// Excluded from coverage as a real-host seam: each only hands work to URLSession or to the
// file system calls. Building the request, reading the answer, and the token file's rules
// are MonitorCore's `LyricsNudger` and `TokenFile`, tested there; `NudgeSeamsSmokeTests`
// proves both seams at a stub server on 127.0.0.1 and in a throwaway folder.
import Foundation
import MonitorCore

import protocol MenubarKitCore.Cancellable

/// `HTTPPoster` over its own ephemeral URLSession: no cache, no cookies, a timeout on each
/// request, and the answer read only up to the byte cap. The relay's `Host` check needs no
/// header of ours: URLSession writes the URL's own `127.0.0.1:<port>`.
@MainActor
public final class URLSessionPoster: HTTPPoster {
  private let session: URLSession

  /// A poster on its own ephemeral session.
  public init() {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
    session = URLSession(configuration: configuration)
  }

  /// Post `request` off the main thread, then call `done` on the main actor.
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
      await done(outcome)
    }
    return TaskHandle(task: task)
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
    let descriptor = open(file.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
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
    let count = read(descriptor, &buffer, buffer.count)
    guard count >= 0, let token = TokenFile.token(in: Data(buffer[0..<count])) else {
      return .refused("does not hold a token")
    }
    return .token(token)
  }
}
