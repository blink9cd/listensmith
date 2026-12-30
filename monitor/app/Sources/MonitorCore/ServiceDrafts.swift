// Pure service role, draft, validation error, and outcome summary models for the
// Monitor Setup & Doctor Services tab.
import Foundation

/// The Listensmith services and adapters shown in the Services tab.
public enum ServiceRole: String, CaseIterable, Sendable, Equatable, Identifiable {
  case store
  case linernotes
  case relay
  case monitor
  case appleMusic
  case spotify
  case podcasts
  case youtubeMusic

  /// Stable identifier for SwiftUI pickers and tests.
  public var id: String { rawValue }

  /// Human-readable service title.
  public var displayName: String {
    switch self {
    case .store: "Store"
    case .linernotes: "Liner Notes"
    case .relay: "Relay"
    case .monitor: "Monitor"
    case .appleMusic: "Apple Music"
    case .spotify: "Spotify"
    case .podcasts: "Podcasts"
    case .youtubeMusic: "YouTube Music"
    }
  }

  /// Whether Monitor manages this role's install/uninstall lifecycle via CLI.
  public var isManagedService: Bool {
    self != .youtubeMusic
  }
}

/// Bind address choice when installing or updating the Relay service.
public enum RelayBindMode: String, CaseIterable, Sendable, Equatable, Identifiable {
  /// Omit `--bind` so the installer preserves its current binding.
  case keepCurrent
  /// Pass `--bind=` to listen on all local interfaces (LAN).
  case allInterfaces
  /// Pass `--bind=127.0.0.1` to restrict listening to loopback.
  case loopbackOnly

  /// Stable identifier for SwiftUI pickers and tests.
  public var id: String { rawValue }

  /// Human-readable label shown in the Relay bind picker.
  public var displayName: String {
    switch self {
    case .keepCurrent: "Keep current"
    case .allInterfaces: "All interfaces (LAN)"
    case .loopbackOnly: "Loopback only (127.0.0.1)"
    }
  }
}

/// Editable fields for `listensmith store install`.
public struct StoreServiceDraft: Equatable, Sendable {
  /// Optional `--export-destination` folder path.
  public var exportDestination: String
  /// Optional `--data-dir` folder path.
  public var dataDir: String
  /// Optional `--port` TCP port (`1...65535`).
  public var portText: String
  /// Optional `--export-time` daily export time (`HH:MM`, `00:00`–`23:59`).
  public var exportTime: String

  /// Build a Store service draft.
  public init(
    exportDestination: String = "",
    dataDir: String = "",
    portText: String = "",
    exportTime: String = ""
  ) {
    self.exportDestination = exportDestination
    self.dataDir = dataDir
    self.portText = portText
    self.exportTime = exportTime
  }
}

/// Editable fields for `listensmith linernotes install`.
public struct LinernotesServiceDraft: Equatable, Sendable {
  /// Optional `--albums` folder path.
  public var albumsDir: String
  /// Whether to pass `--daily` to install the daily background check.
  public var daily: Bool

  /// Build a Liner Notes service draft.
  public init(albumsDir: String = "", daily: Bool = false) {
    self.albumsDir = albumsDir
    self.daily = daily
  }
}

/// Editable fields for `listensmith relay install`.
public struct RelayServiceDraft: Equatable, Sendable {
  /// Newline-separated music root folders passed as repeated `--music-root=DIR` flags.
  public var musicRootsText: String
  /// Optional `--local-name` Bonjour/local host label.
  public var localName: String
  /// Whether to keep the current bind address, bind all interfaces, or bind loopback only.
  public var bindMode: RelayBindMode
  /// Optional `--scrobbler` script path.
  public var scrobblerPath: String

  /// Build a Relay service draft.
  public init(
    musicRootsText: String = "",
    localName: String = "",
    bindMode: RelayBindMode = .keepCurrent,
    scrobblerPath: String = ""
  ) {
    self.musicRootsText = musicRootsText
    self.localName = localName
    self.bindMode = bindMode
    self.scrobblerPath = scrobblerPath
  }
}

/// Editable fields for `listensmith monitor install`.
public struct MonitorServiceDraft: Equatable, Sendable {
  /// Optional `--scrobbler` script path.
  public var scrobblerPath: String

  /// Build a Monitor service draft.
  public init(scrobblerPath: String = "") {
    self.scrobblerPath = scrobblerPath
  }
}

/// Editable fields for `listensmith apple-music install`.
public struct AppleMusicServiceDraft: Equatable, Sendable {
  /// Optional `--store-port` TCP port (`1...65535`).
  public var storePortText: String
  /// Optional `--relay-port` TCP port (`1...65535`).
  public var relayPortText: String

  /// Build an Apple Music adapter service draft.
  public init(storePortText: String = "", relayPortText: String = "") {
    self.storePortText = storePortText
    self.relayPortText = relayPortText
  }
}

/// Editable fields for `listensmith spotify install`.
public struct SpotifyServiceDraft: Equatable, Sendable {
  /// Optional `--store-port` TCP port (`1...65535`).
  public var storePortText: String
  /// Optional `--relay-port` TCP port (`1...65535`).
  public var relayPortText: String

  /// Build a Spotify adapter service draft.
  public init(storePortText: String = "", relayPortText: String = "") {
    self.storePortText = storePortText
    self.relayPortText = relayPortText
  }
}

/// Editable fields for `listensmith podcasts install`.
public struct PodcastsServiceDraft: Equatable, Sendable {
  /// Optional `--store-port` TCP port (`1...65535`).
  public var storePortText: String
  /// Optional `--relay-port` TCP port (`1...65535`).
  public var relayPortText: String

  /// Build a Podcasts adapter service draft.
  public init(storePortText: String = "", relayPortText: String = "") {
    self.storePortText = storePortText
    self.relayPortText = relayPortText
  }
}

/// Validation failure produced before running a service install command.
public enum ServiceCommandError: Error, Equatable, Sendable {
  /// Store port is not an integer in `1...65535`.
  case invalidPort
  /// Store export time is not `HH:MM` in `00:00`–`23:59`.
  case invalidExportTime
  /// An input field contains a NUL byte.
  case nulByte

  /// User-facing explanation of the validation error.
  public var message: String {
    switch self {
    case .invalidPort: "Port must be an integer between 1 and 65535."
    case .invalidExportTime: "Export time must use HH:MM (00:00–23:59)."
    case .nulByte: "Fields must not contain NUL bytes."
    }
  }
}

/// Formatted summary and diagnostic output of one service management command.
public struct ServiceOutcomeSummary: Equatable, Sendable {
  /// Whether the command exited with code 0.
  public let succeeded: Bool
  /// Single-line status summary for the Services tab banner.
  public let message: String
  /// Trimmed command output for the log box.
  public let output: String

  /// Build an outcome summary.
  public init(succeeded: Bool, message: String, output: String) {
    self.succeeded = succeeded
    self.message = message
    self.output = output
  }
}
