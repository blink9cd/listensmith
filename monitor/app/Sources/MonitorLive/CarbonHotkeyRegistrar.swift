// System-wide keyboard shortcuts over Carbon's EventHotKey API: permissionless on macOS
// (no Accessibility or Input Monitoring prompt) and zero third-party packages.
//
// Excluded from coverage as a real-host seam: it translates `GlobalHotkeyAction` to Carbon
// key codes and forwards `kEventHotKeyPressed` back to the main actor. Registration
// lifecycle and dispatch are tested in MonitorCoreTests; key-code mapping is smoke-tested in
// MonitorLiveTests.
import Carbon.HIToolbox
import Foundation
import MonitorCore
import os

import protocol MenubarKitCore.Cancellable

/// `GlobalHotkeyRegistrar` backed by Carbon's `RegisterEventHotKey` and `InstallEventHandler`.
@MainActor
public final class CarbonHotkeyRegistrar: GlobalHotkeyRegistrar {
  /// Four-character signature (`LSMH`, Listensmith Monitor Hotkey) tagging our Carbon hotkeys.
  nonisolated static let signature: OSType = 0x4C53_4D48
  /// The modifier mask shared by all five Monitor global hotkeys: Control + Option + Command.
  static let modifiers: UInt32 = UInt32(controlKey | optionKey | cmdKey)

  /// One Carbon key specification: virtual key code and Carbon modifier flags.
  struct KeySpec: Equatable, Sendable {
    let keyCode: UInt32
    let modifiers: UInt32
  }

  private static let log = Logger(subsystem: "local.listensmith.monitor", category: "hotkeys")

  private var nextID: UInt32 = 1
  private var handlers: [UInt32: @MainActor @Sendable () -> Void] = [:]
  private var hotKeyRefs: [UInt32: EventHotKeyRef] = [:]
  private var eventHandlerRef: EventHandlerRef?

  /// A Carbon hotkey registrar; installs its Carbon event handler on first registration.
  public init() {}

  /// The Carbon virtual key code and modifier flags for `action`.
  static func keySpec(for action: GlobalHotkeyAction) -> KeySpec {
    let code: Int
    switch action {
    case .lyricsEarlier: code = kVK_ANSI_LeftBracket
    case .lyricsLater: code = kVK_ANSI_RightBracket
    case .lyricsReset: code = kVK_ANSI_Backslash
    case .toggleBarLine: code = kVK_ANSI_L
    case .openLivePage: code = kVK_ANSI_O
    }
    return KeySpec(keyCode: UInt32(code), modifiers: modifiers)
  }

  /// Register `action` with Carbon so pressing it invokes `handler` on the main actor.
  /// Canceling the returned handle unregisters the hotkey.
  public func register(
    _ action: GlobalHotkeyAction, handler: @escaping @MainActor @Sendable () -> Void
  ) -> any Cancellable {
    installEventHandlerIfNeeded()
    let id = nextID
    nextID += 1
    let spec = Self.keySpec(for: action)
    let hotKeyID = EventHotKeyID(signature: Self.signature, id: id)
    var ref: EventHotKeyRef?
    let status = RegisterEventHotKey(
      spec.keyCode, spec.modifiers, hotKeyID, GetApplicationEventTarget(), 0, &ref)
    if status == noErr, let ref {
      handlers[id] = handler
      hotKeyRefs[id] = ref
    } else {
      Self.log.error(
        "could not register hotkey \(action.rawValue, privacy: .public): OSStatus \(status)")
    }
    return CarbonHotkeyHandle { [weak self] in
      self?.unregister(id: id)
    }
  }

  /// Install the application-target Carbon keyboard handler once.
  private func installEventHandlerIfNeeded() {
    guard eventHandlerRef == nil else { return }
    var eventType = EventTypeSpec(
      eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
    let userData = Unmanaged.passUnretained(self).toOpaque()
    var installed: EventHandlerRef?
    let status = InstallEventHandler(
      GetApplicationEventTarget(), carbonHotkeyCallback, 1, &eventType, userData, &installed)
    if status == noErr {
      eventHandlerRef = installed
    } else {
      Self.log.error("could not install hotkey event handler: OSStatus \(status)")
    }
  }

  /// Unregister the hotkey with `id`, removing its handler and releasing its Carbon ref.
  private func unregister(id: UInt32) {
    handlers.removeValue(forKey: id)
    if let ref = hotKeyRefs.removeValue(forKey: id) {
      UnregisterEventHotKey(ref)
    }
    if hotKeyRefs.isEmpty, let handlerRef = eventHandlerRef {
      RemoveEventHandler(handlerRef)
      eventHandlerRef = nil
    }
  }

  /// Invoke the registered handler for `id`, if still active.
  fileprivate func dispatch(id: UInt32) {
    handlers[id]?()
  }
}

/// C-compatible Carbon event handler forwarding `kEventHotKeyPressed` to `CarbonHotkeyRegistrar`.
private func carbonHotkeyCallback(
  _: EventHandlerCallRef?, event: EventRef?, userData: UnsafeMutableRawPointer?
) -> OSStatus {
  guard let event, let userData else { return OSStatus(eventNotHandledErr) }
  var hotKeyID = EventHotKeyID()
  let status = GetEventParameter(
    event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil,
    MemoryLayout<EventHotKeyID>.size, nil, &hotKeyID)
  guard status == noErr, hotKeyID.signature == CarbonHotkeyRegistrar.signature else {
    return OSStatus(eventNotHandledErr)
  }
  let registrar = Unmanaged<CarbonHotkeyRegistrar>.fromOpaque(userData).takeUnretainedValue()
  let id = hotKeyID.id
  MainActor.assumeIsolated {
    registrar.dispatch(id: id)
  }
  return noErr
}

/// A `Cancellable` handle that unregisters one Carbon hotkey at most once.
@MainActor
private final class CarbonHotkeyHandle: Cancellable {
  private var onCancel: (@MainActor () -> Void)?

  init(onCancel: @escaping @MainActor () -> Void) {
    self.onCancel = onCancel
  }

  func cancel() {
    let action = onCancel
    onCancel = nil
    action?()
  }
}
