// Renders the box's marks to pixels, so the barline's height is checked as SwiftUI draws it,
// beside the notes it must match.
import AppKit
import SwiftUI
import Testing

@testable import MonitorCore
@testable import MonitorLive

/// How many pixels per point the box marks render at, so a pixel of ink is a quarter point.
private let boxScale: CGFloat = 4

/// `mark` as the box draws it, in black, rendered at `boxScale`.
@MainActor
private func renderBoxMark(_ mark: LyricMark) -> NSBitmapImageRep? {
  let renderer = ImageRenderer(content: LyricMarkView(mark: mark).foregroundStyle(.black))
  renderer.scale = boxScale
  return renderer.cgImage.map { NSBitmapImageRep(cgImage: $0) }
}

/// In the box too, the barline stands as tall as the notes' ink: its top and bottom rows
/// match the gap's notes' within a pixel.
@MainActor
@Test func theBoxBarlineMatchesTheNotesInk() throws {
  let notes = try #require(renderBoxMark(.gap))
  let barline = try #require(renderBoxMark(.end))
  let noteRows = inkedRows(notes)
  let barRows = inkedRows(barline)
  #expect(
    spansAgree(noteRows, barRows),
    "notes \(String(describing: noteRows)), barline \(String(describing: barRows))")
}
