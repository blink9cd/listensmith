// The Recap window: renders the interactive offline HTML recap in-app via WKWebView
// by default, with controls to pick period/ranking/format and optional Browser/Finder actions.
//
// Excluded from coverage as a real-host seam: AppKit, SwiftUI, and WebKit only.
import AppKit
import Foundation
import MonitorCore
import SwiftUI

/// Singleton window controller hosting `RecapView`.
@MainActor
final class RecapWindowController {
  static let shared = RecapWindowController()

  private var window: NSWindow?

  private init() {}

  /// Show the Recap window in the Dock, bringing it to the front.
  func show(state: AppState) {
    let target = window ?? makeWindow(state: state)
    window = target
    DockWindowCoordinator.shared.present(target)
  }

  private func makeWindow(state: AppState) -> NSWindow {
    let view = RecapView(state: state)
    let hosting = NSHostingView(rootView: view)
    let created = NSWindow(
      contentRect: NSRect(x: 0, y: 0, width: 1040, height: 760),
      styleMask: [.titled, .closable, .resizable, .miniaturizable],
      backing: .buffered,
      defer: false
    )
    created.title = "Listensmith Recap"
    created.minSize = NSSize(width: 720, height: 520)
    created.isReleasedWhenClosed = false
    created.center()
    created.contentView = hosting
    return created
  }
}

/// Interactive controls + in-app WKWebView viewer for `listensmith recap`.
struct RecapView: View {
  @ObservedObject var state: AppState
  @State private var draft = RecapDraft(
    yearText: String(Calendar.current.component(.year, from: Date()))
  )
  @State private var running = false
  @State private var statusMessage: String?
  @State private var statusIsError = false
  @State private var lastOutputPath: String?
  @State private var renderedHTML: String?
  @State private var renderedText: String?
  @State private var renderNonce = 0
  @State private var didAutoLoad = false

  var body: some View {
    VStack(spacing: 0) {
      RecapToolbar(
        draft: $draft,
        running: running,
        lastOutputPath: lastOutputPath,
        onGenerate: runRecap,
        onChoosePath: chooseOutputPath,
        onChooseStore: chooseStorePath
      )
      Divider()
      if let statusMessage, statusIsError || (renderedHTML == nil && renderedText == nil) {
        Text(statusMessage)
          .font(.callout)
          .foregroundStyle(statusIsError ? Color.red : Color.secondary)
          .textSelection(.enabled)
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(.horizontal, 14)
          .padding(.vertical, 8)
      }
      contentPane
    }
    .onAppear {
      if !didAutoLoad {
        if state.controller.currentSettings != nil {
          didAutoLoad = true
        }
        runRecap()
      }
    }
  }

  @ViewBuilder
  private var contentPane: some View {
    if let html = renderedHTML {
      RecapWebView(html: html, nonce: renderNonce) { message in
        statusIsError = true
        statusMessage = message
      }
    } else if let text = renderedText {
      ScrollView {
        Text(verbatim: text)
          .font(.system(.body, design: .monospaced))
          .textSelection(.enabled)
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(16)
      }
    } else {
      VStack(spacing: 10) {
        if running {
          ProgressView()
          Text("Generating your recap…").foregroundStyle(.secondary)
        } else {
          Text("Choose a period above and click Generate.")
            .foregroundStyle(.secondary)
        }
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
  }

  private func chooseOutputPath() {
    let panel = NSSavePanel()
    panel.nameFieldStringValue = "listensmith-recap.\(draft.format.fileExtension)"
    if panel.runModal() == .OK, let url = panel.url {
      draft.outputPath = url.path
    }
  }

  private func chooseStorePath() {
    let panel = NSOpenPanel()
    panel.canChooseFiles = true
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    panel.prompt = "Use Store"
    panel.message = "Choose a listens.sqlite3 database file for this recap."
    if panel.runModal() == .OK, let url = panel.url {
      draft.storePath = url.path
    }
  }

  private func runRecap() {
    guard let settings = state.controller.currentSettings else {
      statusIsError = true
      statusMessage = "Monitor settings are not loaded yet. Open Setup & Doctor first."
      return
    }
    switch RecapCommands.command(
      settings: settings, draft: draft, fallbackDirectory: NSTemporaryDirectory()
    ) {
    case .failure(let error):
      statusIsError = true
      statusMessage = error.message
    case .success(let built):
      running = true
      statusIsError = false
      statusMessage = "Generating recap…"
      let format = draft.format
      state.controller.runCommand(built.command) { outcome in
        running = false
        switch RecapCommands.feedback(for: outcome, outputPath: built.outputPath) {
        case .succeeded(let path):
          lastOutputPath = path
          statusIsError = false
          statusMessage = "Saved to \(path)"
          loadGeneratedFile(path: path, format: format)
        case .empty:
          lastOutputPath = nil
          renderedHTML = nil
          renderedText = nil
          statusIsError = false
          statusMessage = "No listens found for the selected period."
        case .error(let message):
          statusIsError = true
          statusMessage = message
        }
      }
    }
  }

  private func loadGeneratedFile(path: String, format: RecapFormat) {
    guard let content = try? String(contentsOfFile: path, encoding: .utf8) else {
      statusIsError = true
      statusMessage = "Saved to \(path), but could not read it back for in-app display."
      return
    }
    if format == .html {
      renderedText = nil
      renderedHTML = content
      renderNonce += 1
    } else {
      renderedHTML = nil
      renderedText = content
    }
  }
}

/// Compact top toolbar for picking period, ranking, top count, store, format, and export actions.
private struct RecapToolbar: View {
  @Binding var draft: RecapDraft
  let running: Bool
  let lastOutputPath: String?
  let onGenerate: () -> Void
  let onChoosePath: () -> Void
  let onChooseStore: () -> Void

  var body: some View {
    VStack(spacing: 8) {
      primaryRow
      optionsRow
    }
    .padding(.horizontal, 14)
    .padding(.vertical, 10)
  }

  private var primaryRow: some View {
    HStack(spacing: 10) {
      Picker("Period", selection: $draft.periodMode) {
        Text("Year").tag(RecapPeriodMode.year)
        Text("Range").tag(RecapPeriodMode.range)
        Text("All Time").tag(RecapPeriodMode.allTime)
      }
      .labelsHidden()
      .frame(width: 96)

      if draft.periodMode == .year {
        TextField("YYYY", text: $draft.yearText).frame(width: 60)
      } else if draft.periodMode == .range {
        TextField("YYYY-MM-DD", text: $draft.fromDate).frame(width: 96)
        Text("–").foregroundStyle(.secondary)
        TextField("YYYY-MM-DD", text: $draft.toDate).frame(width: 96)
      }

      Picker("Rank", selection: $draft.rankBy) {
        Text("By Plays").tag(RecapRankBy.count)
        Text("By Time").tag(RecapRankBy.time)
      }
      .labelsHidden()
      .frame(width: 96)

      Picker("Format", selection: $draft.format) {
        Text("HTML").tag(RecapFormat.html)
        Text("Text").tag(RecapFormat.text)
        Text("JSON").tag(RecapFormat.json)
      }
      .labelsHidden()
      .frame(width: 78)

      Button("Generate") { onGenerate() }
        .keyboardShortcut(.defaultAction)
        .disabled(running)

      if running {
        ProgressView().controlSize(.small)
      }

      Spacer()

      Button("Save To…") { onChoosePath() }
      if let lastOutputPath {
        Button("Open in Browser") {
          NSWorkspace.shared.open(URL(fileURLWithPath: lastOutputPath))
        }
        Button("Reveal") {
          NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: lastOutputPath)])
        }
      }
    }
  }

  private var optionsRow: some View {
    HStack(spacing: 8) {
      Text("Top").foregroundStyle(.secondary)
      TextField("10", text: $draft.topText)
        .frame(width: 44)
        .accessibilityLabel("Top items count")

      Divider().frame(height: 14)

      Button("Store…") { onChooseStore() }
      if !draft.storePath.isEmpty {
        Text(URL(fileURLWithPath: draft.storePath).lastPathComponent)
          .lineLimit(1)
          .truncationMode(.middle)
          .foregroundStyle(.secondary)
          .help(draft.storePath)
        Button {
          draft.storePath = ""
        } label: {
          Image(systemName: "xmark.circle.fill")
            .foregroundStyle(.secondary)
        }
        .buttonStyle(.borderless)
        .accessibilityLabel("Use default store")
        .help("Reset to default store")
      } else {
        Text("Default store").foregroundStyle(.tertiary)
      }

      Spacer()
    }
    .controlSize(.small)
  }
}
