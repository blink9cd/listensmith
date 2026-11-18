import Testing

@testable import MonitorCore

@Test func aFreshFollowerFollowsWithNoDelay() {
  let follow = ScrollFollow()
  #expect(follow.isFollowing(at: 0))
  #expect(follow.snapBackDelay(at: 0) == nil)
}

@Test func theSnapBackWaitIsFourSeconds() {
  #expect(ScrollFollow.snapBackSeconds == 4)
}

@Test func aHandScrollStopsFollowingAtOnce() {
  var follow = ScrollFollow()
  follow.handScrolled(at: 10)
  #expect(!follow.isFollowing(at: 10))
  #expect(follow.snapBackDelay(at: 10) == 4)
}

@Test func justUnderFourSecondsLaterItStillWaits() {
  var follow = ScrollFollow()
  follow.handScrolled(at: 10)
  #expect(!follow.isFollowing(at: 13.9))
  let delay = follow.snapBackDelay(at: 13.9) ?? -1
  #expect(abs(delay - 0.1) < 1e-9)
}

@Test func exactlyFourSecondsLaterItFollowsAgain() {
  var follow = ScrollFollow()
  follow.handScrolled(at: 10)
  #expect(follow.isFollowing(at: 14))
  #expect(follow.snapBackDelay(at: 14) == nil)
}

@Test func aSecondHandScrollPushesTheSnapBackOut() {
  var follow = ScrollFollow()
  follow.handScrolled(at: 10)
  follow.handScrolled(at: 12)
  #expect(!follow.isFollowing(at: 14))
  #expect(follow.snapBackDelay(at: 14) == 2)
  #expect(follow.isFollowing(at: 16))
}

@Test func resetFollowsAgainAtOnce() {
  var follow = ScrollFollow()
  follow.handScrolled(at: 10)
  follow.reset()
  #expect(follow.isFollowing(at: 10))
  #expect(follow == ScrollFollow())
}
