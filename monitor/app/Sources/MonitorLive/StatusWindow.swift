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
  static let size = NSSize(width: 560, height: 620)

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

/// Every tool's status card, with Refresh.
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
        VStack(alignment: .leading, spacing: 12) {
          ForEach(state.controller.statusSections(), id: \.title) { section in
            SectionCardView(section: section, podcastsAppBundle: state.podcastsAppBundle)
          }
        }
        .padding(14)
      }
    }
    .frame(minWidth: 440, minHeight: 360)
  }
}

/// One tool's card: header with status pill, aligned key-value rows, callout, and actions.
private struct SectionCardView: View {
  private static let labelWidth: CGFloat = 145
  private static let cardCornerRadius: CGFloat = 10

  let section: StatusSection
  let podcastsAppBundle: URL

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      headerRow
      if let note = section.note {
        Text(note)
          .font(.callout)
          .foregroundStyle(.secondary)
          .fixedSize(horizontal: false, vertical: true)
      }
      if !section.rows.isEmpty {
        rowsBlock
      }
      if hasCallout {
        calloutBox
      }
      if section.remediation == .podcastsFullDiskAccess {
        podcastsRemediationBlock
      }
    }
    .textSelection(.enabled)
    .padding(12)
    .background(
      RoundedRectangle(cornerRadius: Self.cardCornerRadius)
        .fill(Color.primary.opacity(0.04))
    )
    .overlay(
      RoundedRectangle(cornerRadius: Self.cardCornerRadius)
        .stroke(Color.secondary.opacity(0.18), lineWidth: 1)
    )
  }

  private var headerRow: some View {
    HStack(alignment: .center, spacing: 8) {
      LightDot(light: section.light.kitLight)
      Text(section.title)
        .font(.headline)
      Spacer(minLength: 8)
      StatusPill(text: section.verdict, light: section.light)
    }
  }

  private var rowsBlock: some View {
    VStack(alignment: .leading, spacing: 4) {
      ForEach(Array(section.rows.enumerated()), id: \.offset) { _, row in
        HStack(alignment: .firstTextBaseline, spacing: 12) {
          Text(row.label)
            .foregroundStyle(.secondary)
            .frame(width: Self.labelWidth, alignment: .leading)
          Text(row.value)
            .frame(maxWidth: .infinity, alignment: .leading)
            .fixedSize(horizontal: false, vertical: true)
        }
        .font(.callout)
      }
    }
  }

  private var hasCallout: Bool {
    section.problem != nil || !section.reasonLines.isEmpty
  }

  private var calloutCopyText: String {
    var parts: [String] = []
    if let problem = section.problem {
      parts.append(problem)
    }
    parts.append(contentsOf: section.reasons)
    return parts.joined(separator: "\n")
  }

  private var calloutTint: Color {
    section.light == .attention ? .orange : .secondary
  }

  private var calloutBox: some View {
    VStack(alignment: .leading, spacing: 6) {
      HStack(alignment: .top, spacing: 8) {
        VStack(alignment: .leading, spacing: 4) {
          if let problem = section.problem {
            Text(problem)
              .foregroundStyle(.orange)
              .fixedSize(horizontal: false, vertical: true)
          }
          // Verbatim: the text is the tool's, and a localized key would render Markdown in it.
          ForEach(Array(section.reasonLines.enumerated()), id: \.offset) { _, line in
            Text(verbatim: line)
              .fixedSize(horizontal: false, vertical: true)
          }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        Button("Copy") {
          copyToPasteboard(calloutCopyText)
        }
        .buttonStyle(.borderless)
        .font(.caption)
        .foregroundStyle(.secondary)
      }
    }
    .font(.callout)
    .padding(8)
    .background(
      RoundedRectangle(cornerRadius: 6)
        .fill(calloutTint.opacity(0.08))
    )
    .overlay(
      RoundedRectangle(cornerRadius: 6)
        .stroke(calloutTint.opacity(0.22), lineWidth: 1)
    )
  }

  private var podcastsRemediationBlock: some View {
    VStack(alignment: .leading, spacing: 6) {
      Text(
        "macOS does not prompt for Full Disk Access. "
          + "Reveal the app in Finder and drag it into the list, or click + there."
      )
      .font(.caption)
      .foregroundStyle(.secondary)
      .fixedSize(horizontal: false, vertical: true)
      HStack(spacing: 8) {
        Button("Open Full Disk Access Settings") {
          SystemActions.openFullDiskAccessSettings()
        }
        Button("Reveal App in Finder") {
          SystemActions.revealInFinder(podcastsAppBundle)
        }
        .disabled(!FileManager.default.fileExists(atPath: podcastsAppBundle.path))
      }
    }
  }

  private func copyToPasteboard(_ text: String) {
    let pasteboard = NSPasteboard.general
    pasteboard.clearContents()
    pasteboard.setString(text, forType: .string)
  }
}

/// A subtle capsule badge for a tool's status verdict.
private struct StatusPill: View {
  let text: String
  let light: Light

  private var tint: Color {
    switch light {
    case .good: .green
    case .attention: .orange
    case .unknown, .pending, .waiting: .secondary
    }
  }

  var body: some View {
    Text(text)
      .font(.caption.weight(.medium))
      .foregroundStyle(light == .good || light == .attention ? tint : .secondary)
      .padding(.horizontal, 8)
      .padding(.vertical, 3)
      .background(Capsule().fill(tint.opacity(0.14)))
      .overlay(Capsule().stroke(tint.opacity(0.28), lineWidth: 1))
  }
}
