// How the Monitor's own state reads in the kit's terms: a health light as the kit's light,
// and the bar's dot and spoken label.
import MenubarKitCore
import Testing

@testable import MonitorCore

/// The menu draws each row through the kit's `HealthRow`, whose light has no `pending`: a
/// row not yet asked draws as the kit's gray `unknown` dot, its detail still saying so.
@Test func eachLightDrawsAsTheKitsLight() {
  let lights: [MonitorCore.Light] = [.good, .attention, .unknown, .pending, .waiting]
  let kit: [MenubarKitCore.Light] = [.good, .attention, .unknown, .waiting, .waiting]
  #expect(lights.map(\.kitLight) == kit)
}

/// A model showing `line` in the bar, lit or not.
private func model(line: BarLine?, attention: Bool) -> MenuModel {
  MenuModel(attention: attention, content: .unconfigured("unused"), barLine: line)
}

/// The invented bar line the label tests read.
private let line = BarLine(state: .playing, content: .line("lanterns low"))

@Test func theBarShowsTheAttentionDotOnlyWhenSomethingNeedsALook() {
  #expect(model(line: nil, attention: true).barDot == .attention)
  #expect(model(line: nil, attention: false).barDot == nil)
}

@Test func aQuietBareGlyphReadsAsTheAppsName() {
  #expect(model(line: nil, attention: false).spokenLabel == "Listensmith Monitor")
}

@Test func aLitBareGlyphReadsTheKitsWordsForTheDot() {
  #expect(
    model(line: nil, attention: true).spokenLabel
      == "Listensmith Monitor: \(BarSpeech.words(for: .attention))")
}

@Test func theSongLineReadsFirst() {
  #expect(
    model(line: line, attention: false).spokenLabel
      == "Listensmith Monitor: playing, lanterns low")
}

@Test func theKitsWordsFollowTheSongLineWhenTheDotShows() {
  #expect(
    model(line: line, attention: true).spokenLabel
      == "Listensmith Monitor: playing, lanterns low, alert")
}
