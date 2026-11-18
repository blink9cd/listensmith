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

  /// The box's height in the menu's body font, the system font at its standard size.
  @MainActor static var menuHeight: CGFloat {
    let font = NSFont.systemFont(ofSize: NSFont.systemFontSize)
    let lineHeight = NSLayoutManager().defaultLineHeight(for: font).rounded(.up)
    return height(lineHeight: lineHeight, spacing: rowSpacing)
  }
}

/// The section under the track, with the menu's own sideways inset.
struct LyricsSectionView: View {
  let section: LyricsSection
  let state: AppState

  var body: some View {
    Group {
      switch section {
      case .timed(let lines, let current, let following):
        TimedLyricsBox(lines: lines, current: current, following: following) {
          state.controller.lyricsHandScrolled()
        }
      case .untimed(let note, let text):
        VStack(alignment: .leading, spacing: 4) {
          LyricsNote(text: note)
          ScrollView {
            Text(text).frame(maxWidth: .infinity, alignment: .leading)
          }
          .frame(height: LyricsBox.menuHeight)
        }
      case .none(let note):
        LyricsNote(text: note)
      }
    }
    .padding(.horizontal, 10).padding(.vertical, 4)
  }
}

/// A one-line note about the lyrics: caption, secondary, italic.
private struct LyricsNote: View {
  let text: String

  var body: some View {
    Text(text).font(.caption).italic().foregroundStyle(.secondary)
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
  /// it, or a mark centered.
  @ViewBuilder
  private func row(_ content: LyricContent, isCurrent: Bool) -> some View {
    switch content {
    case .line(let text):
      Text(text)
        .fontWeight(isCurrent ? .semibold : .regular)
        .foregroundStyle(isCurrent ? .primary : .secondary)
        .lineLimit(isCurrent ? LyricsBox.currentLineLimit : LyricsBox.otherLineLimit)
        .truncationMode(.tail)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
    case .mark(let mark):
      LyricMarkView(mark: mark)
        .foregroundStyle(isCurrent ? .primary : .secondary)
        .frame(maxWidth: .infinity, alignment: .center)
    }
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

/// A mark as an SF Symbol, small and light as in the menu bar: the gap's note
/// `LyricMark.gapNotes` times a space apart, every other mark its symbol alone. Read aloud as
/// the mark's name.
private struct LyricMarkView: View {
  /// The space between the gap's notes, in points.
  static let noteSpacing: CGFloat = 4

  let mark: LyricMark

  var body: some View {
    let count = mark == .gap ? LyricMark.gapNotes : 1
    // Spaced as a space between characters would be: the gap reads as the live page's ♪ ♪ ♪.
    HStack(spacing: Self.noteSpacing) {
      ForEach(0..<count, id: \.self) { _ in Image(systemName: mark.symbolName) }
    }
    .accessibilityElement(children: .ignore)
    .imageScale(.small)
    .fontWeight(.light)
    .accessibilityLabel(mark.spokenName)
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
