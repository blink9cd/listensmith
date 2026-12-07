import Foundation
import struct MenubarKitCore.Command

/// The four pieces whose health the menu can show, in the menu's order. The scrobbler's row
/// shows only when the settings name a scrobbler.
public enum Tool: String, CaseIterable, Sendable {
  /// The Music.app adapter, with its own script.
  case scrobbler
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
    case .relay: "Relay"
    case .store: "Store"
    case .linernotes: "Linernotes"
    }
  }
}

/// The status commands' shared settings.
public enum StatusCommands {
  /// How long one status command may run. A status reads local files and at most one
  /// loopback request, so this is generous; a hung one shows as "cannot judge".
  public static let timeoutSeconds: Double = 20
}

extension MonitorSettings {
  /// The command printing `tool`'s status answer: `<python> <scrobbler> status --json`
  /// for the scrobbler, `<python> <listensmith> <tool> status --json` for the rest. Nil for
  /// the scrobbler when the settings name none: there is nothing to ask.
  public func statusCommand(for tool: Tool) -> Command? {
    let arguments: [String]
    if tool == .scrobbler {
      guard let scrobbler else { return nil }
      arguments = [scrobbler, "status", "--json"]
    } else {
      arguments = [listensmith, tool.rawValue, "status", "--json"]
    }
    return Command(
      executable: python, arguments: arguments, timeoutSeconds: StatusCommands.timeoutSeconds)
  }

  /// Each tool these settings can ask, with its status command, in the menu's order: every
  /// tool but the scrobbler when the settings name none, so it has no row and never lights
  /// the dot.
  public var statusCommands: [(tool: Tool, command: Command)] {
    Tool.allCases.compactMap { tool in statusCommand(for: tool).map { (tool, $0) } }
  }
}
