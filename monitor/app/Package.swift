// swift-tools-version: 6.0
// Listensmith Monitor: the menu-bar app showing what is playing, the health of the four
// pieces, and a few actions. A tested core, a thin live layer, and the executable.
import PackageDescription

let package = Package(
  name: "ListensmithMonitor",
  platforms: [.macOS(.v14)],
  products: [.executable(name: "listensmith-monitor", targets: ["listensmith-monitor"])],
  targets: [
    .target(name: "MonitorCore"),
    .target(name: "MonitorLive", dependencies: ["MonitorCore"]),
    .executableTarget(name: "listensmith-monitor", dependencies: ["MonitorCore", "MonitorLive"]),
    // The unit tests never see the live layer: the tripwire that keeps every test off the
    // real host, since nothing they can reach runs a process or opens a connection.
    .testTarget(name: "MonitorCoreTests", dependencies: ["MonitorCore"]),
    // The live layer's smoke tests at its process and HTTP boundaries: throwaway /bin/sh
    // scripts in a temporary folder, and a stub server bound to 127.0.0.1 only. Nothing in
    // them reaches the relay, the store, or any file outside its own temporary folder.
    .testTarget(name: "MonitorLiveTests", dependencies: ["MonitorCore", "MonitorLive"]),
  ]
)
