// swift-tools-version: 6.0
// Listensmith's Apple Podcasts adapter: pure core library, macOS executable, and unit tests.
import PackageDescription

#if os(macOS)
  let products: [Product] = [
    .executable(name: "PodcastsApp", targets: ["PodcastsApp"])
  ]
  let targets: [Target] = [
    .target(name: "PodcastsCore"),
    .executableTarget(name: "PodcastsApp", dependencies: ["PodcastsCore"]),
    .testTarget(name: "PodcastsCoreTests", dependencies: ["PodcastsCore"]),
  ]
#else
  let products: [Product] = []
  let targets: [Target] = [
    .target(name: "PodcastsCore"),
    .testTarget(name: "PodcastsCoreTests", dependencies: ["PodcastsCore"]),
  ]
#endif

let package = Package(
  name: "PodcastsAdapter",
  platforms: [.macOS(.v14)],
  products: products,
  targets: targets
)
