// Borderless floating desktop lyrics strip (item 49).
//
// Excluded from coverage as a real-host seam: AppKit panel lifecycle, pointer hover,
// screen-sharing exclusion, and SwiftUI rendering. Visibility, 2-line selection, word/line
// progress, and snap-to-center geometry are tested in MonitorCore (`FloatingStrip.swift`).
import AppKit
import MonitorCore
import SwiftUI

/// Borderless, non-activating panel that never steals focus or appears in screen shares.
/// Handles left-mouse dragging directly in `sendEvent` so clicks anywhere on the strip
/// (including over scrolling text) move 1:1 with zero macOS edge-snapping or clamping.
private final class FloatingStripPanel: NSPanel {
  var isDragging = false
  var onDragEnd: ((NSPoint) -> Void)?
  private var didDragMove = false
  private var dragStartMouse: NSPoint?
  private var dragStartOrigin: NSPoint?
  override var canBecomeKey: Bool { false }
  override var canBecomeMain: Bool { false }

  func cancelDrag() {
    isDragging = false
    didDragMove = false
    dragStartMouse = nil
    dragStartOrigin = nil
  }

  override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect {
    frameRect
  }

  override func sendEvent(_ event: NSEvent) {
    switch event.type {
    case .leftMouseDown:
      isDragging = true
      didDragMove = false
      dragStartMouse = NSEvent.mouseLocation
      dragStartOrigin = frame.origin
      return
    case .leftMouseDragged where isDragging:
      if let startMouse = dragStartMouse, let startOrigin = dragStartOrigin {
        let now = NSEvent.mouseLocation
        var nextX = startOrigin.x + (now.x - startMouse.x)
        var nextY = startOrigin.y + (now.y - startMouse.y)
        if let screen = NSScreen.screens.first(where: { $0.frame.contains(now) })
          ?? self.screen ?? NSScreen.main
        {
          let bounds = screen.visibleFrame
          nextX = min(max(nextX, bounds.minX), max(bounds.minX, bounds.maxX - frame.width))
          nextY = min(max(nextY, bounds.minY), max(bounds.minY, bounds.maxY - frame.height))
        }
        didDragMove = true
        setFrameOrigin(NSPoint(x: nextX, y: nextY))
      }
      return
    case .leftMouseUp where isDragging:
      let moved = didDragMove
      cancelDrag()
      if moved { onDragEnd?(frame.origin) }
      return
    default:
      super.sendEvent(event)
    }
  }
}

/// Manages the singleton floating desktop lyrics strip window and its hover/drag lifecycle.
@MainActor
final class FloatingLyricsWindowController: NSObject {
  private static let stripWidth: CGFloat = 640
  private static let stripHeight: CGFloat = 104
  private static let originXKey = "floatingLyricsStripOriginX"
  private static let originYKey = "floatingLyricsStripOriginY"

  private var panel: FloatingStripPanel?
  private var tickTimer: Timer?
  private var screenObserver: Any?
  private var lastTargetAlpha: CGFloat?
  private weak var state: AppState?
  private let modelBox = StripModelBox()

  /// Synchronize panel visibility and lyrics content with `state`.
  func sync(state: AppState) {
    self.state = state
    guard let model = state.controller.floatingStrip() else {
      hide()
      return
    }
    if modelBox.model != model {
      modelBox.model = model
    }
    let panel = ensurePanel()
    updateHoverFade(for: panel)
    if !panel.isVisible {
      position(panel)
      panel.orderFrontRegardless()
    }
    startTicker()
  }

  /// Hide the strip and stop its animation timer.
  private func hide() {
    tickTimer?.invalidate()
    tickTimer = nil
    lastTargetAlpha = nil
    panel?.cancelDrag()
    panel?.orderOut(nil)
  }

  /// Create the borderless floating panel once.
  private func ensurePanel() -> FloatingStripPanel {
    if let existing = panel { return existing }
    let frame = NSRect(x: 0, y: 0, width: Self.stripWidth, height: Self.stripHeight)
    let created = FloatingStripPanel(
      contentRect: frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered,
      defer: false)
    created.level = .floating
    created.isOpaque = false
    created.backgroundColor = .clear
    created.hasShadow = false
    created.sharingType = .none
    created.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
    created.onDragEnd = { origin in
      UserDefaults.standard.set(Double(origin.x), forKey: Self.originXKey)
      UserDefaults.standard.set(Double(origin.y), forKey: Self.originYKey)
    }
    created.contentView = NSHostingView(rootView: FloatingStripView(box: modelBox))
    position(created)
    screenObserver = NotificationCenter.default.addObserver(
      forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
    ) { [weak self] _ in
      MainActor.assumeIsolated {
        guard let self, let panel = self.panel, panel.isVisible else { return }
        if !NSScreen.screens.contains(where: { $0.visibleFrame.intersects(panel.frame) }) {
          panel.cancelDrag()
          self.position(panel)
        }
      }
    }
    panel = created
    return created
  }

  /// Place `panel` at the saved position when it still intersects a connected screen, else center.
  private func position(_ panel: NSPanel) {
    let defaults = UserDefaults.standard
    if defaults.object(forKey: Self.originXKey) != nil,
      defaults.object(forKey: Self.originYKey) != nil
    {
      let saved = NSPoint(
        x: defaults.double(forKey: Self.originXKey),
        y: defaults.double(forKey: Self.originYKey))
      let savedRect = NSRect(origin: saved, size: panel.frame.size)
      if NSScreen.screens.contains(where: { $0.visibleFrame.intersects(savedRect) }) {
        panel.setFrameOrigin(saved)
        return
      }
    }
    guard let screen = NSScreen.main ?? NSScreen.screens.first else { return }
    let vis = screen.visibleFrame
    let bounds = StripBounds(
      minX: Double(vis.minX), minY: Double(vis.minY),
      width: Double(vis.width), height: Double(vis.height))
    let size = StripSize(width: Double(Self.stripWidth), height: Double(Self.stripHeight))
    let origin = FloatingStrip.defaultOrigin(size: size, in: bounds)
    panel.setFrameOrigin(NSPoint(x: origin.originX, y: origin.originY))
  }

  /// Run a lightweight 15 fps timer only while visible so word progress and hover-hide stay smooth.
  private func startTicker() {
    guard tickTimer == nil else { return }
    tickTimer = Timer.scheduledTimer(withTimeInterval: 1.0 / 15.0, repeats: true) { [weak self] _ in
      MainActor.assumeIsolated { self?.tick() }
    }
  }

  /// Refresh live word/line progress and hover-hide state.
  private func tick() {
    guard let state, let panel, panel.isVisible else {
      hide()
      return
    }
    guard let model = state.controller.floatingStrip() else {
      hide()
      return
    }
    if modelBox.model != model {
      modelBox.model = model
    }
    updateHoverFade(for: panel)
  }

  /// Hide and pass clicks through when the pointer hovers over the strip (unless Option is held
  /// or a drag is in progress to reposition it).
  private func updateHoverFade(for panel: FloatingStripPanel) {
    let mouse = NSEvent.mouseLocation
    let optionHeld = NSEvent.modifierFlags.contains(.option)
    let keepVisible = optionHeld || panel.isDragging
    let hovering = panel.frame.contains(mouse)
    let hideForHover = hovering && !keepVisible
    panel.ignoresMouseEvents = !keepVisible
    let targetAlpha: CGFloat = hideForHover ? 0.0 : 1.0
    if lastTargetAlpha != targetAlpha {
      lastTargetAlpha = targetAlpha
      panel.animator().alphaValue = targetAlpha
    }
  }
}

/// Observable holder bridging controller updates into `FloatingStripView`.
@MainActor
private final class StripModelBox: ObservableObject {
  @Published var model: FloatingStripModel?
}

/// Two-line frosted glass lyrics strip matching the approved item 49 mockup.
private struct FloatingStripView: View {
  @ObservedObject var box: StripModelBox

  var body: some View {
    if let model = box.model {
      VStack(spacing: 4) {
        Text("\(model.trackTitle) · \(model.artistName)")
          .font(.system(size: 11, weight: .semibold))
          .foregroundStyle(Color.white.opacity(0.55))
          .lineLimit(1)
        CurrentLineView(model: model)
        if let next = model.next {
          Text(displayText(for: next))
            .font(.system(size: 14, weight: .medium))
            .foregroundStyle(Color.white.opacity(0.62))
            .lineLimit(1)
            .truncationMode(.tail)
        }
      }
      .padding(.horizontal, 24)
      .padding(.vertical, 12)
      .frame(maxWidth: .infinity, maxHeight: .infinity)
      .background(
        RoundedRectangle(cornerRadius: 20, style: .continuous)
          .fill(Color(red: 0.06, green: 0.07, blue: 0.11).opacity(0.84))
          .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
              .strokeBorder(Color.white.opacity(0.14), lineWidth: 1)
          )
      )
      .padding(6)
    }
  }

  private func displayText(for content: LyricContent) -> String {
    switch content {
    case .line(let text): return text
    case .mark(.start): return "♪"
    case .mark(.gap): return "♪ ♪ ♪"
    case .mark(.end): return "■"
    }
  }
}

/// Active lyric line: horizontal auto-scrolling single-word orange spotlight for word-timed
/// tracks, or clean scaled single line with progress bar for line-synced tracks.
private struct CurrentLineView: View {
  let model: FloatingStripModel

  var body: some View {
    if !model.words.isEmpty {
      let activeIndex = model.words.firstIndex(where: \.isCurrent)
      ScrollViewReader { proxy in
        ScrollView(.horizontal, showsIndicators: false) {
          HStack(spacing: 6) {
            ForEach(model.words.indices, id: \.self) { idx in
              let word = model.words[idx]
              Text(word.text)
                .font(.system(size: 20, weight: .bold))
                .foregroundStyle(
                  word.isCurrent
                    ? Color(red: 0.99, green: 0.65, blue: 0.35)
                    : Color.white
                )
                .fixedSize()
                .id(idx)
            }
          }
          .padding(.horizontal, 28)
          .frame(minWidth: 580)
        }
        .mask(
          LinearGradient(
            stops: [
              .init(color: .clear, location: 0),
              .init(color: .black, location: 0.03),
              .init(color: .black, location: 0.97),
              .init(color: .clear, location: 1),
            ],
            startPoint: .leading, endPoint: .trailing
          )
        )
        .onAppear {
          if let activeIndex {
            proxy.scrollTo(activeIndex, anchor: .center)
          }
        }
        .onChange(of: activeIndex) { _, idx in
          if let idx {
            withAnimation(.easeOut(duration: 0.2)) {
              proxy.scrollTo(idx, anchor: .center)
            }
          }
        }
      }
      .id(text(for: model.current))
      .frame(height: 28)
    } else if case .mark(let mark) = model.current, mark == .start || mark == .gap {
      let count = mark == .gap ? LyricMark.gapNotes : 1
      TimelineView(.periodic(from: .now, by: 0.35)) { context in
        let step = Int(context.date.timeIntervalSinceReferenceDate / 0.35) % (count + 1)
        HStack(spacing: 10) {
          ForEach(0..<count, id: \.self) { idx in
            let lit = idx == step
            Text("♪")
              .font(.system(size: 22, weight: .bold))
              .foregroundStyle(
                lit
                  ? Color(red: 0.99, green: 0.65, blue: 0.35)
                  : Color.white.opacity(0.38)
              )
              .offset(y: lit ? -2 : 0)
              .animation(.easeInOut(duration: 0.2), value: lit)
          }
        }
      }
      .frame(height: 28)
    } else {
      VStack(spacing: 4) {
        Text(text(for: model.current))
          .font(.system(size: 20, weight: .bold))
          .foregroundStyle(Color.white)
          .lineLimit(1)
          .minimumScaleFactor(0.75)
          .truncationMode(.tail)
        GeometryReader { geo in
          ZStack(alignment: .leading) {
            Capsule().fill(Color.white.opacity(0.14))
            Capsule()
              .fill(Color(red: 0.99, green: 0.78, blue: 0.24))
              .frame(width: max(0, geo.size.width * model.lineProgress))
          }
        }
        .frame(height: 2.5)
        .frame(maxWidth: 320)
      }
    }
  }

  private func text(for content: LyricContent) -> String {
    switch content {
    case .line(let text): return text
    case .mark(.start): return "♪"
    case .mark(.gap): return "♪ ♪ ♪"
    case .mark(.end): return "■"
    }
  }
}
