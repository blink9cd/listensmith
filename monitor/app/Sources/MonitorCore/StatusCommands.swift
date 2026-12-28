import Foundation
import struct MenubarKitCore.Command

/// The six pieces whose health the menu can show, in the menu's order. The scrobbler's row
/// shows only when the settings name a scrobbler, and Spotify's and Podcasts' rows show only
/// when their optional adapters are installed.
public enum Tool: String, CaseIterable, Sendable {
  /// The Music.app adapter, with its own script.
  case scrobbler
  /// The optional macOS Spotify desktop adapter.
  case spotify
  /// The optional macOS Apple Podcasts adapter.
  case podcasts
  /// The relay serving the live page.
  case relay
  /// The listen store.
  case store
  /// The liner-notes fetcher.
  case linernotes

  /// The name a row shows.
  public var displayName: String {
    switch self {
    case .scrobbler: "Scrobbler"
    case .spotify: "Spotify"
    case .podcasts: "Podcasts"
    case .relay: "Relay"
    case .store: "Store"
    case .linernotes: "Linernotes"
    }
  }
}

/// The status commands' shared settings.
public enum StatusCommands {
  /// How long one status command may run. It outlasts the tools' own budget for `status
  /// --json` (`JSON_BUDGET_S` in the store's `store_report.py`), so on a busy machine a tool
  /// says itself what was slow; a command past it is slow too, never a fault.
  public static let timeoutSeconds: Double = 60
}

extension MonitorSettings {
  /// The command printing `tool`'s status answer: `<python> <scrobbler> status --json`
  /// for the scrobbler, `<python> <listensmith> <tool> status --json` for the rest. Nil for
  /// the scrobbler when the settings name none, and nil for Spotify or Podcasts when not
  /// installed.
  public func statusCommand(
    for tool: Tool, spotifyInstalled: Bool = false, podcastsInstalled: Bool = false
  ) -> Command? {
    let arguments: [String]
    if tool == .scrobbler {
      guard let scrobbler else { return nil }
      arguments = [scrobbler, "status", "--json"]
    } else if tool == .spotify, !spotifyInstalled {
      return nil
    } else if tool == .podcasts, !podcastsInstalled {
      return nil
    } else {
      arguments = [listensmith, tool.rawValue, "status", "--json"]
    }
    return Command(
      executable: python, arguments: arguments, timeoutSeconds: StatusCommands.timeoutSeconds)
  }

  /// Each tool these settings can ask, with its status command, in the menu's order.
  public func statusCommands(
    spotifyInstalled: Bool = false, podcastsInstalled: Bool = false
  ) -> [(tool: Tool, command: Command)] {
    Tool.allCases.compactMap { tool in
      statusCommand(
        for: tool, spotifyInstalled: spotifyInstalled, podcastsInstalled: podcastsInstalled
      ).map { (tool, $0) }
    }
  }

  /// Each non-optional tool (plus configured scrobbler) these settings can ask, in menu order.
  public var statusCommands: [(tool: Tool, command: Command)] {
    statusCommands(spotifyInstalled: false, podcastsInstalled: false)
  }
}
