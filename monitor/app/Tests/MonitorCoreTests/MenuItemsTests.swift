import AppKit
import Testing

@testable import MonitorCore

@Test func theSectionHeadersReadAsDecided() {
  #expect(MenuText.songHeader == "SONG")
  #expect(MenuText.lyricsHeader == "LYRICS")
  #expect(MenuText.healthHeader == "HEALTH")
  #expect(MenuText.listensmithHeader == "LISTENSMITH")
  #expect(MenuText.startAtLogin == "Start at login")
}

@Test func theItemsReadAsDecided() {
  #expect(MenuItemKind.openPage.title == "Open Live Page")
  #expect(MenuItemKind.copyPageLink.title == "Copy Live Page Link")
  #expect(MenuItemKind.linernotesReview.title == "Liner Notes Review…")
  #expect(MenuItemKind.storePlayEdit.title == "Edit Store Plays…")
  #expect(MenuItemKind.recap.title == "Recap…")
  #expect(MenuItemKind.studio.title == "Open Studio")
  #expect(MenuItemKind.fullStatus.title == "Show Full Status…")
  #expect(MenuItemKind.setupDoctor.title == "Setup & Doctor…")
  #expect(MenuItemKind.settings.title == MenuText.preferencesItem)
  #expect(MenuItemKind.quit.title == "Quit")
}

@Test func theItemsKeepTheirShortcuts() {
  #expect(MenuItemKind.openPage.shortcut == "o")
  #expect(MenuItemKind.copyPageLink.shortcut == nil)
  #expect(MenuItemKind.linernotesReview.shortcut == nil)
  #expect(MenuItemKind.storePlayEdit.shortcut == nil)
  #expect(MenuItemKind.recap.shortcut == nil)
  #expect(MenuItemKind.studio.shortcut == nil)
  #expect(MenuItemKind.fullStatus.shortcut == "s")
  #expect(MenuItemKind.setupDoctor.shortcut == nil)
  #expect(MenuItemKind.settings.shortcut == ",")
  #expect(MenuItemKind.quit.shortcut == "q")
}

/// Settings is the kit's in-place disclosure: it keeps the menu open; every other
/// item closes it first.
@Test func onlySettingsOpensInPlace() {
  #expect(MenuItemKind.allCases.filter(\.opensInPlace) == [.settings])
}

@Test func theItemsFallIntoActionsThenStatusAndSettingsThenQuit() {
  #expect(
    MenuItemKind.groups == [
      [.openPage, .copyPageLink],
      [.linernotesReview, .storePlayEdit, .recap, .studio],
      [.fullStatus, .setupDoctor, .settings],
      [.quit],
    ])
  #expect(MenuItemKind.unconfiguredGroups == [[.setupDoctor], [.settings], [.quit]])
}

/// A mistyped symbol name draws nothing at all, so each must resolve on this macOS.
@Test(arguments: MenuItemKind.allCases) func everyItemsSymbolExists(_ item: MenuItemKind) {
  #expect(NSImage(systemSymbolName: item.symbol, accessibilityDescription: nil) != nil)
}

@Test func everyItemHasItsOwnSymbol() {
  #expect(Set(MenuItemKind.allCases.map(\.symbol)).count == MenuItemKind.allCases.count)
}
