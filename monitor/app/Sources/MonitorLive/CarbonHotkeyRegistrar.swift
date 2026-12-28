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
  // Mutated only on the main actor; copied in deinit and released on the main thread.
  nonisolated(unsafe) private var hotKeyRefs: [UInt32: EventHotKeyRef] = [:]
  nonisolated(unsafe) private var eventHandlerRef: EventHandlerRef?
  nonisolated(unsafe) private var callbackBox: Unmanaged<CallbackBox>?

  /// A Carbon hotkey registrar; installs its Carbon event handler on first registration.
  public init() {}

  deinit {
    let teardown = TeardownRefs(
      handlerRef: eventHandlerRef, box: callbackBox, refs: Array(hotKeyRefs.values))
    guard !teardown.isEmpty else { return }
    // Carbon HIToolbox is main-thread-only; CallbackBox holds a weak owner already zeroed here.
    if Thread.isMainThread {
      teardown.releaseNow()
    } else {
      DispatchQueue.main.async {
        teardown.releaseNow()
      }
    }
  }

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
    guard installEventHandlerIfNeeded() else {
      return CarbonHotkeyHandle {}
    }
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
      return CarbonHotkeyHandle { [weak self] in
        self?.unregister(id: id)
      }
    }
    Self.log.error(
      "could not register hotkey \(action.rawValue, privacy: .public): OSStatus \(status)")
    removeEventHandlerIfUnused()
    return CarbonHotkeyHandle {}
  }

  /// Install the application-target Carbon keyboard handler once; returns whether it is active.
  private func installEventHandlerIfNeeded() -> Bool {
    if eventHandlerRef != nil { return true }
    var eventType = EventTypeSpec(
      eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
    let retainedBox = Unmanaged.passRetained(CallbackBox(self))
    var installed: EventHandlerRef?
    let status = InstallEventHandler(
      GetApplicationEventTarget(), carbonHotkeyCallback, 1, &eventType, retainedBox.toOpaque(),
      &installed)
    if status == noErr, let installed {
      eventHandlerRef = installed
      callbackBox = retainedBox
      return true
    }
    retainedBox.release()
    Self.log.error("could not install hotkey event handler: OSStatus \(status)")
    return false
  }

  /// Remove the Carbon event handler whenever no hotkeys remain registered.
  private func removeEventHandlerIfUnused() {
    if hotKeyRefs.isEmpty, let handlerRef = eventHandlerRef {
      RemoveEventHandler(handlerRef)
      eventHandlerRef = nil
      callbackBox?.release()
      callbackBox = nil
    }
  }

  /// Unregister the hotkey with `id`, removing its handler and releasing its Carbon ref.
  private func unregister(id: UInt32) {
    handlers.removeValue(forKey: id)
    if let ref = hotKeyRefs.removeValue(forKey: id) {
      UnregisterEventHotKey(ref)
    }
    removeEventHandlerIfUnused()
  }

  /// Invoke the registered handler for `id`, if still active.
  fileprivate func dispatch(id: UInt32) {
    handlers[id]?()
  }
}

/// Weak-owner bridge retained as Carbon `userData` until `RemoveEventHandler` completes on main.
private final class CallbackBox: @unchecked Sendable {
  weak var owner: CarbonHotkeyRegistrar?

  init(_ owner: CarbonHotkeyRegistrar) {
    self.owner = owner
  }
}

/// Snapshot of Carbon refs transferred from `deinit` to the main thread for safe teardown.
private struct TeardownRefs: @unchecked Sendable {
  let handlerRef: EventHandlerRef?
  let box: Unmanaged<CallbackBox>?
  let refs: [EventHotKeyRef]

  var isEmpty: Bool {
    handlerRef == nil && box == nil && refs.isEmpty
  }

  func releaseNow() {
    if let handlerRef {
      RemoveEventHandler(handlerRef)
    }
    box?.release()
    for ref in refs {
      UnregisterEventHotKey(ref)
    }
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
  let box = Unmanaged<CallbackBox>.fromOpaque(userData).takeUnretainedValue()
  let id = hotKeyID.id
  MainActor.assumeIsolated {
    box.owner?.dispatch(id: id)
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
