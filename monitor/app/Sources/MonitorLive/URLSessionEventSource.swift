// The relay's event stream, read over URLSession.
//
// Excluded from coverage as a real-host seam: it only opens the connection and hands its
// bytes on, a line at a time. Parsing, reconnecting, and the escalating retry are
// MonitorCore's, and tested there.
import Foundation
import MonitorCore

import protocol MenubarKitCore.Cancellable

/// `EventSource` over `URLSession.bytes`: each line of the body is handed on as it ends,
/// and one past `SSEParser.maxLineBytes` is dropped (`SSELineBuffer`).
@MainActor
public final class URLSessionEventSource: EventSource {
  /// The longest the stream may stay silent, in seconds. The relay sends a keepalive every
  /// 15, so a quieter stream is a dead one and ends, which schedules a reconnect.
  public static let idleTimeoutSeconds: Double = 45

  private let session: URLSession

  /// A source on its own ephemeral session: no cache, no cookies.
  public init() {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.timeoutIntervalForRequest = Self.idleTimeoutSeconds
    configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
    session = URLSession(configuration: configuration)
  }

  /// Open `url` and stream its body to `onChunk`, a line at a time, then `onEnd`.
  public func connect(
    to url: URL, onChunk: @escaping @MainActor @Sendable (Data) -> Void,
    onEnd: @escaping @MainActor @Sendable (String) -> Void
  ) -> any Cancellable {
    let session = session
    let task = Task.detached {
      let reason = await Self.stream(url, session: session, onChunk: onChunk)
      await onEnd(reason)
    }
    return TaskHandle(task: task)
  }

  /// Read `url`'s body to its end, handing on each line; the reason it ended.
  nonisolated private static func stream(
    _ url: URL, session: URLSession, onChunk: @escaping @MainActor @Sendable (Data) -> Void
  ) async -> String {
    do {
      let (bytes, response) = try await session.bytes(from: url)
      let status = (response as? HTTPURLResponse)?.statusCode ?? 0
      guard status == 200 else { return "the relay answered HTTP \(status)" }
      // The parser's own line cap, applied here too, so a line with no end cannot grow
      // this buffer before the parser ever sees it.
      var lines = SSELineBuffer()
      for try await byte in bytes {
        guard let line = lines.take(byte) else { continue }
        await onChunk(line)
      }
      return "the stream ended"
    } catch {
      return error.localizedDescription
    }
  }
}

/// A running task's handle: canceling it cancels the task, which closes its stream.
@MainActor
final class TaskHandle: Cancellable {
  private let task: Task<Void, Never>

  init(task: Task<Void, Never>) {
    self.task = task
  }

  func cancel() {
    task.cancel()
  }
}
