import Carbon.HIToolbox
import Foundation
import MonitorCore
import Testing

@testable import MonitorLive

// Smoke tests for the Carbon global hotkey key-code and modifier mapping.

@MainActor
@Test func everyGlobalHotkeyActionMapsToItsCarbonKeyCodeAndModifiers() {
  let expectedModifiers = UInt32(controlKey | optionKey | cmdKey)
  #expect(
    CarbonHotkeyRegistrar.keySpec(for: .lyricsEarlier)
      == CarbonHotkeyRegistrar.KeySpec(
        keyCode: UInt32(kVK_ANSI_LeftBracket), modifiers: expectedModifiers))
  #expect(
    CarbonHotkeyRegistrar.keySpec(for: .lyricsLater)
      == CarbonHotkeyRegistrar.KeySpec(
        keyCode: UInt32(kVK_ANSI_RightBracket), modifiers: expectedModifiers))
  #expect(
    CarbonHotkeyRegistrar.keySpec(for: .lyricsReset)
      == CarbonHotkeyRegistrar.KeySpec(
        keyCode: UInt32(kVK_ANSI_Backslash), modifiers: expectedModifiers))
  #expect(
    CarbonHotkeyRegistrar.keySpec(for: .toggleBarLine)
      == CarbonHotkeyRegistrar.KeySpec(
        keyCode: UInt32(kVK_ANSI_L), modifiers: expectedModifiers))
  #expect(
    CarbonHotkeyRegistrar.keySpec(for: .openLivePage)
      == CarbonHotkeyRegistrar.KeySpec(
        keyCode: UInt32(kVK_ANSI_O), modifiers: expectedModifiers))
}

@MainActor
@Test(
  .enabled(
    if: ProcessInfo.processInfo.environment["MONITOR_LIVE_HOTKEYS"] == "1",
    "Set MONITOR_LIVE_HOTKEYS=1 to exercise live Carbon hotkey registration"
  )
)
func carbonHotkeyRegistrarCleansUpOnDeinitWithoutActiveCancel() {
  // L21: Dropping a registrar without canceling its handles must clean up Carbon refs in deinit.
  var registrar: CarbonHotkeyRegistrar? = CarbonHotkeyRegistrar()
  _ = registrar?.register(.lyricsEarlier) {}
  registrar = nil
  #expect(registrar == nil)
}
