import Foundation
import Testing

@testable import MonitorCore

/// The address to copy for `relay`, on a Mac named `sample-mac.local`.
private func tabletAddress(_ relay: String) -> String {
  TabletAddress.address(for: URL(string: relay)!, hostName: "sample-mac.local")
}

@Test(arguments: [
  ("http://127.0.0.1:47832/", "http://sample-mac.local:47832/"),
  ("http://localhost:47832/", "http://sample-mac.local:47832/"),
  ("http://LocalHost:47832/", "http://sample-mac.local:47832/"),
  ("http://[::1]:47832/", "http://sample-mac.local:47832/"),
  ("http://127.0.0.1/", "http://sample-mac.local/"),
])
func aLoopbackHostBecomesTheMacsName(relay: String, expected: String) {
  #expect(tabletAddress(relay) == expected)
}

@Test func theSchemePortAndPathAreKept() {
  #expect(tabletAddress("https://127.0.0.1:8443/live/") == "https://sample-mac.local:8443/live/")
}

@Test(arguments: ["http://192.0.2.10:47832/", "http://music-box.local:47832/"])
func anAddressOffLoopbackIsLeftAlone(relay: String) {
  #expect(tabletAddress(relay) == relay)
}

@Test func anEmptyHostNameLeavesTheAddressAlone() {
  let relay = URL(string: "http://127.0.0.1:47832/")!
  #expect(TabletAddress.address(for: relay, hostName: "") == "http://127.0.0.1:47832/")
}

@Test(arguments: [
  "http://127.0.0.1:47832/", "http://127.0.0.2:47832/", "http://[::1]:47832/",
  "http://LOCALHOST:47832/",
])
func aLoopbackPageAddressIsNoTablets(page: String) {
  #expect(TabletAddress.isLoopback(page))
}

@Test(arguments: [
  "http://sample-mac.local:47832/", "http://192.0.2.10:47832/", "http://127.example:1/",
  "not a url",
])
func anyOtherPageAddressMayBeATablets(page: String) {
  #expect(!TabletAddress.isLoopback(page))
}
