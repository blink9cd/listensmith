// The menu's lyrics section: timed lyrics in a box that follows the current line, untimed
// lyrics under their note, or the note alone.
//
// Excluded from coverage as a real-host seam: it only draws MonitorCore's tested
// `LyricsSection` and reports hand scrolls to the controller, which owns the snap back.
// Its one sum, the box's height, is checked by MonitorLiveTests.
import AppKit
import MonitorCore
import SwiftUI

/// The lyrics box's size: a fixed number of text rows, whatever the lyrics hold. The box
/// never changes height as the song goes, so the menu holds still.
enum LyricsBox {
  /// How many text rows the box shows at once: the current line's cap and a whole line on
  /// either side of it.
  static let visibleRows = 4
  /// The rows the current line may wrap to; a longer line ends in an ellipsis.
  static let currentLineLimit = 2
  /// The rows every other line may take; a longer one ends in an ellipsis.
  static let otherLineLimit = 1
  /// The space between two rows, in points.
  static let rowSpacing: CGFloat = 2

  /// The row scrolled to the top of the box: the one before the current line, so the
  /// current line and the line after it follow in whole rows; the first row before the
  /// first line and while it is current.
  static func topRow(current: Int?) -> Int {
    max((current ?? 0) - 1, 0)
  }

  /// The height of `visibleRows` rows of `lineHeight`, with `spacing` between them.
  static func height(lineHeight: CGFloat, spacing: CGFloat) -> CGFloat {
    CGFloat(visibleRows) * lineHeight + CGFloat(visibleRows - 1) * spacing
  }

  /// A mark's note as the box draws it: the note symbol in the box's font, small and light,
  /// or nil if the system lacks it.
  @MainActor static var markNote: NSImage? {
    let configuration = NSImage.SymbolConfiguration(
      pointSize: NSFont.systemFontSize, weight: .light, scale: .small)
    return NSImage(systemSymbolName: Glyph.noteSymbol, accessibilityDescription: nil)?
      .withSymbolConfiguration(configuration)
  }

  /// How tall a mark's note's frame is in the box, padding and all: the end's barline takes
  /// the same frame, so it centers in its row as the notes do.
  @MainActor static var markHeight: CGFloat {
    markNote?.size.height ?? NSFont.systemFontSize
  }

  /// The heights, in points from the bottom of the note's frame, that its ink spans: the
  /// barline spans the same, so its top and bottom meet the notes'.
  @MainActor static var markInk: ClosedRange<CGFloat> {
    markNote.map(Glyph.inkSpan(of:)) ?? 0...markHeight
  }

  /// The box's height in the menu's body font, the system font at its standard size.
  @MainActor static var menuHeight: CGFloat {
    let font = NSFont.systemFont(ofSize: NSFont.systemFontSize)
    let lineHeight = NSLayoutManager().defaultLineHeight(for: font).rounded(.up)
    return height(lineHeight: lineHeight, spacing: rowSpacing)
  }
}

/// The section under the track, with the menu's own sideways inset. With no track the
/// section is empty, and the kit's `MenuSection` draws its note as a `MessageLine`, as it
/// draws SONG's, so the two empty sections match; this then draws nothing.
struct LyricsSectionView: View {
  let section: LyricsSection
  let playing: Bool
  let state: AppState

  var body: some View {
    if !section.isEmpty {
      lyrics.padding(.horizontal, 10).padding(.vertical, 4)
    }
  }

  /// The lyrics themselves, or the box, note, and mark that stand for them.
  @ViewBuilder private var lyrics: some View {
    Group {
      switch section {
      case .timed(let lines, let current, let following):
        TimedLyricsBox(
          lines: lines, current: current, following: following, playing: playing, state: state
        ) {
          state.controller.lyricsHandScrolled()
        }
      case .untimed(let note, let text, let mark):
        VStack(alignment: .leading, spacing: 4) {
          LyricsNote(text: note)
          ScrollView {
            Text(text).frame(maxWidth: .infinity, alignment: .leading)
          }
          .frame(height: LyricsBox.menuHeight)
          LyricMarkRow(mark: mark)
        }
      case .none(let note, let mark):
        VStack(alignment: .leading, spacing: 4) {
          LyricsNote(text: note)
          LyricMarkRow(mark: mark)
        }
      case .noTrack, .loading:
        // No track is drawn above; while loading, the header alone for the moment a new
        // track's lyrics take to arrive.
        EmptyView()
      }
    }
  }
}

/// A one-line note about the lyrics: caption, secondary, italic.
private struct LyricsNote: View {
  let text: String

  var body: some View {
    Text(text).font(.caption).italic().foregroundStyle(.secondary)
  }
}

/// The one mark row under untimed lyrics or the no-lyrics note: the gap mark until the relay
/// says ended, the final barline after. It stands for what plays now, so it draws as the timed
/// box's current row does, primary and centered.
private struct LyricMarkRow: View {
  let mark: LyricMark

  var body: some View {
    LyricMarkView(mark: mark)
      .foregroundStyle(.primary)
      .frame(maxWidth: .infinity, alignment: .center)
  }
}

/// Timed lyrics in a box `LyricsBox.visibleRows` rows tall: the current row primary (a line
/// also semibold), the rest secondary. While `following`, the row before the current one
/// (`LyricsBox.topRow`) is scrolled to the top when the menu opens, when the row changes,
/// and when the box snaps back after a hand scroll.
private struct TimedLyricsBox: View {
  let lines: [LyricContent]
  let current: Int?
  let following: Bool
  let playing: Bool
  let state: AppState
  /// Called for each scroll-wheel event over the box.
  let onHandScroll: @MainActor () -> Void

  var body: some View {
    ScrollViewReader { proxy in
      ScrollView {
        VStack(alignment: .leading, spacing: LyricsBox.rowSpacing) {
          ForEach(Array(lines.enumerated()), id: \.offset) { index, line in
            row(line, isCurrent: index == current).id(index)
          }
        }
      }
      .frame(height: LyricsBox.menuHeight)
      .background(ScrollWatcher(onScroll: onHandScroll))
      .onAppear { center(proxy, animated: false) }
      .onChange(of: current) { center(proxy, animated: true) }
      .onChange(of: following) { center(proxy, animated: true) }
    }
  }

  /// One row: a line at the left, wrapping to its row cap and ending in an ellipsis past
  /// it, or a mark centered. Word-timed active lines bold and accent the current word.
  @ViewBuilder
  private func row(_ content: LyricContent, isCurrent: Bool) -> some View {
    switch content {
    case .line(let text):
      if isCurrent {
        let words = state.controller.currentLineWords()
        if playing && !words.isEmpty {
          TimelineView(.periodic(from: .now, by: 0.12)) { _ in
            currentLineText(fallback: text, words: state.controller.currentLineWords())
          }
        } else {
          currentLineText(fallback: text, words: words)
        }
      } else {
        Text(text)
          .fontWeight(.regular)
          .foregroundStyle(.secondary)
          .lineLimit(LyricsBox.otherLineLimit)
          .truncationMode(.tail)
          .fixedSize(horizontal: false, vertical: true)
          .frame(maxWidth: .infinity, alignment: .leading)
      }
    case .mark(let mark):
      LyricMarkView(mark: mark, animate: isCurrent && playing)
        .foregroundStyle(isCurrent ? .primary : .secondary)
        .frame(maxWidth: .infinity, alignment: .center)
    }
  }

  /// Render the active line at constant semibold weight so orange word accents never reflow.
  private func currentLineText(fallback: String, words: [FloatingStripWord]) -> some View {
    let view: Text
    if !words.isEmpty {
      var attributed = AttributedString()
      for (idx, word) in words.enumerated() {
        if idx > 0 { attributed.append(AttributedString(" ")) }
        var part = AttributedString(word.text)
        if word.isCurrent {
          part.foregroundColor = .orange
        }
        attributed.append(part)
      }
      view = Text(attributed).fontWeight(.semibold)
    } else {
      view = Text(fallback).fontWeight(.semibold)
    }
    return
      view
      .foregroundStyle(.primary)
      .lineLimit(LyricsBox.currentLineLimit)
      .truncationMode(.tail)
      .fixedSize(horizontal: false, vertical: true)
      .frame(maxWidth: .infinity, alignment: .leading)
  }

  /// Scroll the row before the current line to the box's top, unless the box is holding a
  /// hand scroll. Top-anchoring whole rows, rather than centering a line that may take two,
  /// keeps every row in view whole.
  private func center(_ proxy: ScrollViewProxy, animated: Bool) {
    guard following, !lines.isEmpty else { return }
    let target = LyricsBox.topRow(current: current)
    if animated {
      withAnimation { proxy.scrollTo(target, anchor: .top) }
    } else {
      proxy.scrollTo(target, anchor: .top)
    }
  }
}

/// Matches the Live page's `gap-wave` CSS animation (`controls.css`: 1.8 s cycle,
/// 0.28 s stagger per note, peaking at 25% and settling back by 60%).
enum LyricWave {
  static let periodSeconds: Double = 1.8
  static let staggerSeconds: Double = 0.28
  static let frameIntervalSeconds: Double = 1.0 / 30.0

  /// Smooth accent intensity in `0...1` for `noteIndex` at `date`.
  static func intensity(at date: Date, noteIndex: Int) -> Double {
    let shifted = date.timeIntervalSinceReferenceDate - Double(noteIndex) * staggerSeconds
    let wrapped = (shifted.truncatingRemainder(dividingBy: periodSeconds) + periodSeconds)
      .truncatingRemainder(dividingBy: periodSeconds)
    let phase = wrapped / periodSeconds
    if phase < 0.25 {
      return 0.5 - 0.5 * cos(.pi * (phase / 0.25))
    }
    if phase < 0.60 {
      return 0.5 + 0.5 * cos(.pi * ((phase - 0.25) / 0.35))
    }
    return 0.0
  }
}

/// A mark, small and light as in the menu bar: the gap's note `LyricMark.gapNotes`
/// times a space apart, the start's note alone, and the end's final barline, a drawn shape
/// as tall as the box's notes. Read aloud as the mark's name.
struct LyricMarkView: View {
  /// The space between the gap's notes, in points.
  static let noteSpacing: CGFloat = 4

  let mark: LyricMark
  /// When true, gently oscillates `.start` / `.gap` notes in accent orange while playing.
  var animate = false

  var body: some View {
    let count = mark == .gap ? LyricMark.gapNotes : 1
    if animate && (mark == .start || mark == .gap) {
      TimelineView(.periodic(from: .now, by: LyricWave.frameIntervalSeconds)) { context in
        HStack(spacing: Self.noteSpacing) {
          ForEach(0..<count, id: \.self) { idx in
            let level = LyricWave.intensity(at: context.date, noteIndex: idx)
            ZStack {
              piece.foregroundStyle(Color.secondary)
              piece.foregroundStyle(Color.orange).opacity(level)
            }
            .offset(y: -1.5 * level)
            .fontWeight(.medium)
          }
        }
      }
      .accessibilityElement(children: .ignore)
      .imageScale(.small)
      .accessibilityLabel(mark.spokenName)
    } else {
      // Spaced as a space between characters would be: the gap reads as the live page's ♪ ♪ ♪.
      HStack(spacing: Self.noteSpacing) {
        ForEach(0..<count, id: \.self) { _ in piece }
      }
      .accessibilityElement(children: .ignore)
      .imageScale(.small)
      .fontWeight(.medium)
      .accessibilityLabel(mark.spokenName)
    }
  }

  /// One piece of the mark: its SF Symbol, or the barline filled in the row's color.
  @ViewBuilder private var piece: some View {
    switch mark.drawing {
    case .symbol(let name):
      Image(systemName: name)
    case .finalBarline:
      let ink = LyricsBox.markInk
      FinalBarlineShape(ink: ink)
        .frame(
          width: FinalBarline.width(height: ink.upperBound - ink.lowerBound),
          height: LyricsBox.markHeight)
    }
  }
}

/// The final barline as a shape: `FinalBarline`'s thin and thick bars spanning `ink`, in
/// points from the frame's bottom, as the note's ink spans its own frame.
private struct FinalBarlineShape: Shape {
  let ink: ClosedRange<CGFloat>

  func path(in rect: CGRect) -> Path {
    let bars = FinalBarline.bars(height: ink.upperBound - ink.lowerBound)
    // A shape's rows count from the top, so the ink's top sits `rect.maxY - ink.upperBound`.
    let top = rect.maxY - ink.upperBound
    var path = Path()
    path.addRect(bars.thin.offsetBy(dx: rect.minX, dy: top))
    path.addRect(bars.thick.offsetBy(dx: rect.minX, dy: top))
    return path
  }
}

/// Reports scroll-wheel events over the view it backs, without consuming them.
private struct ScrollWatcher: NSViewRepresentable {
  let onScroll: @MainActor () -> Void

  func makeNSView(context: Context) -> ScrollWatchView {
    ScrollWatchView(onScroll: onScroll)
  }

  func updateNSView(_ view: ScrollWatchView, context: Context) {
    view.onScroll = onScroll
  }

  static func dismantleNSView(_ view: ScrollWatchView, coordinator: ()) {
    view.stopWatching()
  }
}

/// A view holding a local scroll-wheel monitor while it is in a window: on screen, that is,
/// so the monitor comes and goes with the box.
final class ScrollWatchView: NSView {
  /// Called for each scroll-wheel event inside this view's bounds.
  var onScroll: @MainActor () -> Void
  private var monitor: Any?

  /// A watcher calling `onScroll`, idle until it joins a window.
  init(onScroll: @escaping @MainActor () -> Void) {
    self.onScroll = onScroll
    super.init(frame: .zero)
  }

  @available(*, unavailable, message: "made in code only")
  required init?(coder: NSCoder) { nil }

  override func viewDidMoveToWindow() {
    super.viewDidMoveToWindow()
    stopWatching()
    guard window != nil else { return }
    monitor = NSEvent.addLocalMonitorForEvents(matching: .scrollWheel) { [weak self] event in
      self?.report(event)
      return event
    }
  }

  /// Remove the monitor, if one is installed.
  func stopWatching() {
    guard let monitor else { return }
    NSEvent.removeMonitor(monitor)
    self.monitor = nil
  }

  /// Report `event` when it is in this view's window and inside its bounds.
  private func report(_ event: NSEvent) {
    guard let window, event.window === window else { return }
    let point = convert(event.locationInWindow, from: nil)
    guard bounds.contains(point) else { return }
    onScroll()
  }
}
