import Foundation
import protocol MenubarKitCore.Cancellable
import protocol MenubarKitCore.MenubarClock

/// How the event stream stands.
public enum FeedStatus: Equatable, Sendable {
  /// Connecting, or connected with no view yet.
  case connecting
  /// A view has arrived on the current connection.
  case connected
  /// The last connection ended; a retry is scheduled.
  case unreachable
}

/// The stream's standing and newest view, read together for the menu.
public struct FeedState: Equatable, Sendable {
  /// How the stream stands.
  public let status: FeedStatus
  /// The newest view and its arrival, while connected.
  public let latest: ArrivedView?

  /// A state of `status` with `latest`.
  public init(status: FeedStatus, latest: ArrivedView?) {
    self.status = status
    self.latest = latest
  }
}

/// Follows the relay's `/events` stream: keeps the newest `now` view, and reconnects on
/// an escalating schedule when the stream ends.
@MainActor
public final class NowPlayingFeed {
  /// The waits before each retry, in seconds; the last repeats. A view arriving resets it.
  public static let retryDelays: [Double] = [1, 2, 5, 10, 30]
  /// The event name the relay's views travel under.
  public static let nowEvent = "now"

  /// How the stream stands.
  public private(set) var status = FeedStatus.connecting
  /// The newest view and its arrival, while connected.
  public private(set) var latest: ArrivedView?
  /// `status` and `latest` together.
  public var state: FeedState { FeedState(status: status, latest: latest) }
  /// Called after each change to `status` or `latest`.
  public var onChange: (@MainActor () -> Void)?

  private let url: URL
  private let source: any EventSource
  private let clock: any MenubarClock
  /// The open stream or the scheduled retry, whichever is current.
  private var handle: (any Cancellable)?
  /// Bumped on every connect and stop, so a handler from an older stream does nothing.
  private var generation = 0
  /// Retries since a view last arrived.
  private var failures = 0
  /// The current stream's parser, fresh for each connection.
  private var parser = SSEParser()

  /// A feed of `settings`' event stream through `source`, retrying on `clock`.
  public init(settings: MonitorSettings, source: any EventSource, clock: any MenubarClock) {
    url = settings.eventsURL
    self.source = source
    self.clock = clock
  }

  /// Connect, unless already connected or waiting to retry.
  public func start() {
    guard handle == nil else { return }
    connect()
  }

  /// Close the stream or cancel the retry; nothing from the old stream counts after.
  public func stop() {
    generation += 1
    handle?.cancel()
    handle = nil
  }

  /// Open a fresh stream, its handlers tied to this generation.
  private func connect() {
    generation += 1
    if status != .connecting {
      status = .connecting
      onChange?()
    }
    let current = generation
    parser = SSEParser()
    handle = source.connect(
      to: url,
      onChunk: { [weak self] chunk in
        guard let self, self.generation == current else { return }
        self.take(chunk)
      },
      onEnd: { [weak self] _ in
        guard let self, self.generation == current else { return }
        self.ended()
      })
  }

  /// Parse `chunk`, keeping the newest `now` view it completes.
  private func take(_ chunk: Data) {
    let views = parser.feed(chunk).filter { $0.name == Self.nowEvent }.compactMap {
      RelayView.decode($0.data)
    }
    guard let view = views.last else { return }
    latest = ArrivedView(view: view, arrivedAt: clock.now)
    status = .connected
    failures = 0
    onChange?()
  }

  /// The stream ended: forget its view and schedule the next try.
  private func ended() {
    generation += 1
    latest = nil
    status = .unreachable
    let delay = Self.retryDelays[min(failures, Self.retryDelays.count - 1)]
    failures += 1
    handle = clock.once(after: delay) { [weak self] in self?.connect() }
    onChange?()
  }
}
