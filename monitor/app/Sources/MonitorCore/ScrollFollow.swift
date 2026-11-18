/// Whether the menu's lyrics box follows the current line or holds where the user scrolled
/// it. A hand scroll stops the following; it resumes `snapBackSeconds` after the LAST hand
/// scroll, the rule the live page's own manual scroll uses. Times are the clock's monotonic
/// seconds.
public struct ScrollFollow: Equatable, Sendable {
  /// How long after the last hand scroll the box glides back to the current line.
  public static let snapBackSeconds: Double = 4

  /// When the user last scrolled by hand, or nil when they have not since the last reset.
  private var lastInput: Double?

  /// A box following the current line, with no hand input yet.
  public init() {}

  /// Record a hand scroll at `now`, which restarts the wait before following again.
  public mutating func handScrolled(at now: Double) {
    lastInput = now
  }

  /// Whether the box follows the current line at `now`.
  public func isFollowing(at now: Double) -> Bool {
    snapBackDelay(at: now) == nil
  }

  /// The seconds from `now` until the box follows again, or nil when it already follows.
  /// The live layer schedules one timer on this.
  public func snapBackDelay(at now: Double) -> Double? {
    guard let lastInput else { return nil }
    let remaining = lastInput + Self.snapBackSeconds - now
    return remaining > 0 ? remaining : nil
  }

  /// Follow again at once, forgetting any hand input; used when the track changes.
  public mutating func reset() {
    lastInput = nil
  }
}
