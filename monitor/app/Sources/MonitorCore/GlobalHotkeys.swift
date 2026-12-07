import Foundation
import protocol MenubarKitCore.Cancellable

// System-wide keyboard shortcuts: the five actions, their shortcut hints, the registration
// seam, and the manager that registers and unregisters them together. The live layer backs
// `GlobalHotkeyRegistrar` with Carbon's EventHotKey API; tests back it with a fake.

/// One system-wide keyboard shortcut the Monitor responds to.
public enum GlobalHotkeyAction: String, CaseIterable, Hashable, Sendable {
  /// Nudge timed lyrics earlier (`⌃⌥⌘[`).
  case lyricsEarlier
  /// Nudge timed lyrics later (`⌃⌥⌘]`).
  case lyricsLater
  /// Reset the track's lyrics timing offset (`⌃⌥⌘\`).
  case lyricsReset
  /// Toggle the current lyric line in the menu bar (`⌃⌥⌘L`).
  case toggleBarLine
  /// Open the live page in the default browser (`⌃⌥⌘O`).
  case openLivePage

  /// The shortcut's display hint, using standard macOS modifier glyphs.
  public var shortcutHint: String {
    switch self {
    case .lyricsEarlier: "⌃⌥⌘["
    case .lyricsLater: "⌃⌥⌘]"
    case .lyricsReset: "⌃⌥⌘\\"
    case .toggleBarLine: "⌃⌥⌘L"
    case .openLivePage: "⌃⌥⌘O"
    }
  }
}

extension NudgeStep {
  /// The global hotkey action corresponding to this nudge step.
  public var hotkeyAction: GlobalHotkeyAction {
    switch self {
    case .earlier: .lyricsEarlier
    case .later: .lyricsLater
    case .reset: .lyricsReset
    }
  }
}

/// Registers and unregisters system-wide keyboard shortcuts: Carbon's EventHotKey in the live
/// layer, a recording fake in tests.
@MainActor
public protocol GlobalHotkeyRegistrar: AnyObject {
  /// Register `action`, calling `handler` on the main actor when pressed. Canceling the
  /// returned handle unregisters it.
  func register(
    _ action: GlobalHotkeyAction, handler: @escaping @MainActor @Sendable () -> Void
  ) -> any Cancellable
}

/// Keeps all five global hotkeys registered while enabled and unregistered while disabled.
@MainActor
public final class GlobalHotkeyManager {
  private let registrar: any GlobalHotkeyRegistrar
  private let onAction: @MainActor (GlobalHotkeyAction) -> Void
  private var handles: [GlobalHotkeyAction: any Cancellable] = [:]

  /// Whether the five global hotkeys are currently registered.
  public var isRegistered: Bool { !handles.isEmpty }

  /// A manager registering through `registrar` and dispatching pressed actions to `onAction`.
  public init(
    registrar: any GlobalHotkeyRegistrar,
    onAction: @escaping @MainActor (GlobalHotkeyAction) -> Void
  ) {
    self.registrar = registrar
    self.onAction = onAction
  }

  /// Register all five hotkeys when `enabled` is true, or unregister them when false.
  /// Repeated calls with the same state do nothing.
  public func setEnabled(_ enabled: Bool) {
    if enabled {
      guard handles.isEmpty else { return }
      for action in GlobalHotkeyAction.allCases {
        handles[action] = registrar.register(action) { [weak self] in
          self?.onAction(action)
        }
      }
    } else {
      unregisterAll()
    }
  }

  /// Cancel every active registration.
  public func unregisterAll() {
    for handle in handles.values { handle.cancel() }
    handles = [:]
  }
}
