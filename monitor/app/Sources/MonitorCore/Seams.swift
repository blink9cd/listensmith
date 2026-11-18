import Foundation

// The seams between the tested core and the real host. The live layer implements each
// over a process, a URL session, or the run loop; the tests implement each with a fake.

/// A handle to scheduled or running work; canceling it stops the work.
@MainActor
public protocol Cancellable: AnyObject {
  /// Stop the work. Canceling twice is harmless.
  func cancel()
}

/// The time, and timers on it. The app's clock seam, named apart from the standard
/// library's `Clock` protocol so a file importing both reads unambiguously.
@MainActor
public protocol MonitorClock: AnyObject {
  /// Seconds on a monotonic clock: only differences between readings mean anything.
  var now: Double { get }
  /// Run `body` every `seconds` until canceled, first after one period.
  func repeating(every seconds: Double, _ body: @escaping @MainActor () -> Void)
    -> any Cancellable
  /// Run `body` once, `seconds` from now, unless canceled first.
  func once(after seconds: Double, _ body: @escaping @MainActor () -> Void) -> any Cancellable
}

/// One program to run: its path, its arguments, and how long it may take.
public struct Command: Equatable, Sendable {
  /// The program's absolute path.
  public let executable: String
  /// Its arguments, without the program itself.
  public let arguments: [String]
  /// How long it may run before it is stopped and counted as timed out.
  public let timeoutSeconds: Double

  /// A command running `executable` with `arguments`, stopped after `timeoutSeconds`.
  public init(executable: String, arguments: [String], timeoutSeconds: Double) {
    self.executable = executable
    self.arguments = arguments
    self.timeoutSeconds = timeoutSeconds
  }
}

/// How a command ended.
public enum CommandOutcome: Equatable, Sendable {
  /// It exited with `code`, having written `output` to standard output.
  case exited(code: Int32, output: Data)
  /// It ran past its timeout and was stopped.
  case timedOut
  /// It never started, for the reason given.
  case couldNotStart(String)
}

/// Runs commands off the main thread and reports each outcome on it.
@MainActor
public protocol CommandRunner: AnyObject {
  /// Run `command`, then call `done` once on the main actor with how it ended.
  func run(_ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void)
}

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
  /// Canceling the handle abandons the fetch; a `done` may still follow and must be
  /// ignored by the caller.
  func fetch(
    _ url: URL, timeoutSeconds: Double, maxBytes: Int,
    done: @escaping @MainActor @Sendable (FetchOutcome) -> Void
  ) -> any Cancellable
}
