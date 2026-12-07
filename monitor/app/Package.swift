// swift-tools-version: 6.0
// Listensmith Monitor: the menu-bar app showing what is playing, the health of the four
// pieces, and a few actions. A tested core, a thin live layer, and the executable, on the
// menu-bar kit's seams, runner, clock, and window.
import PackageDescription

let package = Package(
  name: "ListensmithMonitor",
  platforms: [.macOS(.v14)],
  products: [.executable(name: "listensmith-monitor", targets: ["listensmith-monitor"])],
  dependencies: [.package(path: "../../menubar_kit/swift")],
  targets: [
    .target(
      name: "MonitorCore",
      dependencies: [.product(name: "MenubarKitCore", package: "swift")]),
    .target(
      name: "MonitorLive",
      dependencies: [
        "MonitorCore",
        .product(name: "MenubarKitCore", package: "swift"),
        .product(name: "MenubarKitViews", package: "swift"),
      ]),
    .executableTarget(name: "listensmith-monitor", dependencies: ["MonitorCore", "MonitorLive"]),
    // The unit tests never see the live layer: the tripwire that keeps every test off the
    // real host, since nothing they can reach runs a process or opens a connection.
    .testTarget(
      name: "MonitorCoreTests",
      dependencies: ["MonitorCore", .product(name: "MenubarKitCore", package: "swift")]),
    // The live layer's smoke tests at its HTTP boundary: a stub server bound to 127.0.0.1
    // only. Nothing in them reaches the relay, the store, or any file outside its own
    // temporary folder. The process runner's smoke tests are the kit's.
    .testTarget(
      name: "MonitorLiveTests",
      dependencies: [
        "MonitorCore", "MonitorLive", .product(name: "MenubarKitCore", package: "swift"),
      ]),
  ]
)
