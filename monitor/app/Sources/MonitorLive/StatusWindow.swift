// The full-status window: each tool's full status, one section per tool, with Refresh.
//
// Excluded from coverage as a real-host seam: it only draws MonitorCore's tested
// `StatusSection`s, in a window AppKit owns.
import AppKit
import MenubarKitViews
import MonitorCore
import SwiftUI

/// Opens the one status window, making it on first use.
@MainActor
final class StatusWindowController {
  /// The app's one controller.
  static let shared = StatusWindowController()
  /// The window's starting size.
  static let size = NSSize(width: 480, height: 560)

  private var window: NSWindow?

  /// Show the window over `state`, in front, refreshing every tool.
  func show(state: AppState) {
    state.controller.refreshHealth()
    let window = window ?? makeWindow(state: state)
    self.window = window
    DockWindowCoordinator.shared.present(window)
  }

  /// A window holding the status view. It is kept, not released, when closed, so showing
  /// it again reuses it.
  private func makeWindow(state: AppState) -> NSWindow {
    let window = NSWindow(
      contentRect: NSRect(origin: .zero, size: Self.size),
      styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered,
      defer: false)
    window.title = "\(Layout.displayName) Status"
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(rootView: StatusView(state: state))
    window.center()
    return window
  }
}

/// Every tool's section, with Refresh.
struct StatusView: View {
  @ObservedObject var state: AppState

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      HStack {
        Text("Full status").font(.headline)
        Spacer()
        Button("Refresh") { state.controller.refreshHealth() }
      }
      .padding(12)
      Divider()
      ScrollView {
        VStack(alignment: .leading, spacing: 16) {
          ForEach(state.controller.statusSections(), id: \.title) { section in
            SectionView(section: section, podcastsAppBundle: state.podcastsAppBundle)
          }
        }
        .padding(12)
      }
    }
    .frame(minWidth: 360, minHeight: 320)
  }
}

/// One tool's verdict, rows, reasons, and any problem, note, or remediation control.
private struct SectionView: View {
  let section: StatusSection
  let podcastsAppBundle: URL

  var body: some View {
    VStack(alignment: .leading, spacing: 6) {
      HStack(spacing: 8) {
        LightDot(light: section.light.kitLight)
        Text(section.title).font(.title3.bold())
        Text(section.verdict).foregroundStyle(.secondary)
      }
      if let problem = section.problem {
        Text(problem).foregroundStyle(.orange)
      }
      if let note = section.note {
        Text(note).foregroundStyle(.secondary)
      }
      Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 2) {
        ForEach(Array(section.rows.enumerated()), id: \.offset) { _, row in
          GridRow {
            Text(row.label).foregroundStyle(.secondary)
            Text(row.value).textSelection(.enabled)
          }
        }
      }
      // Verbatim: the text is the tool's, and a localized key would render Markdown in it.
      ForEach(Array(section.reasonLines.enumerated()), id: \.offset) { _, line in
        Text(verbatim: line)
      }
      if section.remediation == .podcastsFullDiskAccess {
        Text(
          "macOS does not prompt for Full Disk Access. "
            + "Reveal the app in Finder and drag it into the list, or click + there."
        )
        .font(.caption)
        .foregroundStyle(.secondary)
        HStack(spacing: 8) {
          Button("Open Full Disk Access Settings") {
            SystemActions.openFullDiskAccessSettings()
          }
          Button("Reveal App in Finder") {
            SystemActions.revealInFinder(podcastsAppBundle)
          }
          .disabled(!FileManager.default.fileExists(atPath: podcastsAppBundle.path))
        }
        .padding(.top, 4)
      }
    }
  }
}
