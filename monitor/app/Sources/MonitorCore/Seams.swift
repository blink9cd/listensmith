import Foundation

import protocol MenubarKitCore.Cancellable

// The seams between the tested core and the real host that are the Monitor's own; the
// clock, the command runner, and the handle they return are the menu-bar kit's. The live
// layer implements each over a URL session or a file; the tests implement each with a fake.

/// Opens a streaming HTTP connection and hands over its body as it arrives.
@MainActor
public protocol EventSource: AnyObject {
  /// Connect to `url`, calling `onChunk` with each piece of the body as it arrives and
  /// `onEnd` once when the stream ends or fails, with a reason. Canceling the handle
  /// closes the stream; an `onEnd` may still follow and must be ignored by the caller.
  func connect(
    to url: URL, onChunk: @escaping @MainActor @Sendable (Data) -> Void,
    onEnd: @escaping @MainActor @Sendable (String) -> Void
  ) -> any Cancellable
}

/// How a one-shot HTTP fetch ended.
public enum FetchOutcome: Equatable, Sendable {
  /// The server answered 200 with this body, within the byte cap.
  case fetched(Data)
  /// No usable answer: a connection error, a timeout, a status other than 200, or a body
  /// over the cap, for the reason given.
  case failed(String)
}

/// Fetches one small HTTP body off the main thread and reports it on the main actor.
@MainActor
public protocol HTTPFetcher: AnyObject {
  /// Fetch `url`, giving up after `timeoutSeconds`, and call `done` once on the main actor
  /// with the outcome. A status other than 200, or a body over `maxBytes`, is `.failed`.
  /// Canceling the handle on the main actor abandons the fetch: no `done` follows it.
  func fetch(
    _ url: URL, timeoutSeconds: Double, maxBytes: Int,
    done: @escaping @MainActor @Sendable (FetchOutcome) -> Void
  ) -> any Cancellable
}

/// One small POST: where it goes, its headers and body, and its limits.
public struct PostRequest: Equatable, Sendable {
  /// The address posted to.
  public let url: URL
  /// The request's headers, by name.
  public let headers: [String: String]
  /// The request's body.
  public let body: Data
  /// How long the post may take before it counts as failed.
  public let timeoutSeconds: Double
  /// The largest answer body accepted.
  public let maxBytes: Int

  /// A post of `body` to `url` with `headers`, bounded by `timeoutSeconds` and `maxBytes`.
  public init(
    url: URL, headers: [String: String], body: Data, timeoutSeconds: Double, maxBytes: Int
  ) {
    self.url = url
    self.headers = headers
    self.body = body
    self.timeoutSeconds = timeoutSeconds
    self.maxBytes = maxBytes
  }
}

/// Posts one small HTTP body off the main thread and reports the answer on the main actor.
@MainActor
public protocol HTTPPoster: AnyObject {
  /// Post `request`, then call `done` once on the main actor with the outcome, as
  /// `HTTPFetcher` reports it: a status other than 200, or an answer over the cap, is
  /// `.failed`. Canceling the handle abandons the post; a `done` may still follow and must
  /// be ignored by the caller.
  func post(
    _ request: PostRequest, done: @escaping @MainActor @Sendable (FetchOutcome) -> Void
  ) -> any Cancellable
}

/// What reading the write token gave.
public enum TokenRead: Equatable, Sendable {
  /// The token the file holds.
  case token(String)
  /// The file is missing, unsafe, or holds no token, for the rule given; never its content.
  case refused(String)
}

/// Reads the store's write token, afresh on each call.
@MainActor
public protocol TokenReader: AnyObject {
  /// The token now, or why it cannot be used.
  func readToken() -> TokenRead
}

/// Inspects local file paths without exposing raw filesystem APIs to `MonitorCore`.
@MainActor
public protocol FileProber: AnyObject {
  /// Whether `path` exists and is a regular file.
  func isFile(atPath path: String) -> Bool
  /// Whether `path` itself is a symbolic link.
  func isSymlink(atPath path: String) -> Bool
}

/// Why writing `settings.json` failed.
public enum SettingsWriteError: Error, Equatable, Sendable, CustomStringConvertible {
  /// The target settings path is a symbolic link and was refused.
  case symlinkRefused
  /// The filesystem returned an error.
  case ioError(String)

  /// One-line explanation safe to show in the setup window.
  public var description: String {
    switch self {
    case .symlinkRefused: "settings path is a symbolic link"
    case .ioError(let detail): detail
    }
  }
}

/// Atomically writes `settings.json` bytes with owner-only permissions.
@MainActor
public protocol SettingsWriter: AnyObject {
  /// Write `data` atomically to the configured settings file location.
  func writeSettings(_ data: Data) -> Result<Void, SettingsWriteError>
}
