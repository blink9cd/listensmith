import Testing

@testable import MonitorLive

/// Regression: every timer could fire a tenth of its wait late, up to seconds before a
/// lyric line after a long gap. One-shot timers, which time the
/// lines, the snap back, and the retries, now fire with no slack; repeating ones keep it.
@Test func aOneShotTimerHasNoSlack() {
  #expect(RunLoopClock.tolerance(forInterval: 20, repeats: false) == 0)
}

@Test func aRepeatingTimerKeepsItsShareOfSlack() {
  let expected = 20 * RunLoopClock.toleranceShare
  #expect(RunLoopClock.tolerance(forInterval: 20, repeats: true) == expected)
}
