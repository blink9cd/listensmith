// Interactive progress bar for `NowPlayingView`: renders the track's progress and seeks
// on click/release when the track has a known positive duration.
//
// Excluded from coverage as a real-host seam: AppKit and SwiftUI only; the seek math lives
// in `MonitorCore.PlayerControl.seekPosition(fraction:duration:)`.
import AppKit
import MonitorCore
import SwiftUI

/// Progress bar that emits a clamped target position in seconds on click or drag release.
struct SeekableProgressBar: View {
  let progress: Double
  let durationSeconds: Double?
  let onSeek: (Double) -> Void

  private var canSeek: Bool {
    guard let durationSeconds else { return false }
    return durationSeconds.isFinite && durationSeconds > 0
  }

  var body: some View {
    GeometryReader { proxy in
      ProgressView(value: min(max(progress, 0), 1))
        .tint(.orange)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .contentShape(Rectangle())
        .gesture(
          DragGesture(minimumDistance: 0).onEnded { value in
            guard proxy.size.width > 0, let durationSeconds else { return }
            let fraction = Double(value.location.x / proxy.size.width)
            if let seconds = PlayerControl.seekPosition(
              fraction: fraction, duration: durationSeconds
            ) {
              onSeek(seconds)
            }
          }
        )
    }
    .frame(height: 12)
    .overlay(PointingHandCursor(active: canSeek))
    .accessibilityLabel("Playback position")
    .accessibilityHint(canSeek ? "Click to seek within track" : "")
    .help(canSeek ? "Click to seek" : "")
  }
}

/// AppKit cursor-rect bridge so hovering a seekable bar shows a pointing hand without mutating
/// the global `NSCursor` stack.
private struct PointingHandCursor: NSViewRepresentable {
  let active: Bool

  func makeNSView(context: Context) -> CursorRectView {
    let view = CursorRectView()
    view.active = active
    return view
  }

  func updateNSView(_ nsView: CursorRectView, context: Context) {
    if nsView.active != active {
      nsView.active = active
      nsView.window?.invalidateCursorRects(for: nsView)
    }
  }
}

/// Transparent view that registers a pointing-hand cursor rect while `active` is true.
private final class CursorRectView: NSView {
  var active = false

  override func viewDidMoveToWindow() {
    super.viewDidMoveToWindow()
    window?.invalidateCursorRects(for: self)
  }

  override func resetCursorRects() {
    super.resetCursorRects()
    if active {
      addCursorRect(bounds, cursor: .pointingHand)
    }
  }

  override func hitTest(_ point: NSPoint) -> NSView? {
    nil
  }
}
