// swift-tools-version: 6.0
// Listensmith's Spotify desktop adapter: pure core library, macOS executable, and unit tests.
import PackageDescription

#if os(macOS)
  let products: [Product] = [
    .executable(name: "SpotifyApp", targets: ["SpotifyApp"])
  ]
  let targets: [Target] = [
    .target(name: "SpotifyCore"),
    .executableTarget(name: "SpotifyApp", dependencies: ["SpotifyCore"]),
    .testTarget(name: "SpotifyCoreTests", dependencies: ["SpotifyCore"]),
  ]
#else
  let products: [Product] = []
  let targets: [Target] = [
    .target(name: "SpotifyCore"),
    .testTarget(name: "SpotifyCoreTests", dependencies: ["SpotifyCore"]),
  ]
#endif

let package = Package(
  name: "SpotifyAdapter",
  platforms: [.macOS(.v14)],
  products: products,
  targets: targets
)
