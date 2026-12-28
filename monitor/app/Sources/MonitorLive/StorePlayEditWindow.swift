// Interactive Store Play Editor window: amend play metadata, ignore plays, and undo
// corrections directly from Monitor.app.
//
// Excluded from coverage as a real-host seam: SwiftUI/AppKit window over MonitorCore's
// tested `StorePlaysSnapshot`, `StoreCorrectionsSnapshot`, and `StorePlayEditCommands`.
import AppKit
import MonitorCore
import SwiftUI

import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome

/// Opens and reuses the single Store Play Editor window.
@MainActor
final class StorePlayEditWindowController {
  /// Shared window controller.
  static let shared = StorePlayEditWindowController()
  /// Initial window dimensions.
  static let size = NSSize(width: 720, height: 600)

  private var window: NSWindow?

  /// Show the window in front.
  func show(state: AppState) {
    let window = window ?? makeWindow(state: state)
    self.window = window
    DockWindowCoordinator.shared.present(window)
  }

  private func makeWindow(state: AppState) -> NSWindow {
    let window = NSWindow(
      contentRect: NSRect(origin: .zero, size: Self.size),
      styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered,
      defer: false)
    window.title = "Store"
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(rootView: StorePlayEditView(state: state))
    window.center()
    return window
  }
}

/// Recent plays list, play metadata editor, and corrections history with undo.
struct StorePlayEditView: View {
  @ObservedObject var state: AppState
  @State private var plays: [StorePlay] = []
  @State private var corrections: [StoreCorrection] = []
  @State private var recentLimit = StoreMaintenanceCommands.defaultRecentLimit
  @State private var inFlightCount = 0
  @State private var statusMessage: String?
  @State private var statusIsError = false

  @State private var client = ""
  @State private var playID = ""
  @State private var artistName = ""
  @State private var trackName = ""
  @State private var releaseName = ""
  @State private var clearReleaseName = false
  @State private var additionalInfoJSON = ""

  private var busy: Bool { inFlightCount > 0 }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Text("Store").font(.headline)
        Spacer()
        Button("Refresh") { reloadAll(clearBanner: true) }.disabled(busy)
      }
      if let statusMessage {
        Text(statusMessage)
          .font(.callout)
          .foregroundStyle(statusIsError ? .red : .green)
      }
      TabView {
        editPlaysTab.tabItem { Text("Plays & Edit") }
        correctionsTab.tabItem { Text("Corrections (\(corrections.count))") }
        StoreMaintenanceTab(state: state) {
          reloadAll(clearBanner: false)
        }
        .tabItem { Text("Import & Export") }
      }
    }
    .padding(14)
    .frame(minWidth: 640, minHeight: 500)
    .onAppear { reloadAll(clearBanner: true) }
  }

  private var editPlaysTab: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Picker("Limit", selection: $recentLimit) {
          ForEach(StoreMaintenanceCommands.recentLimitOptions, id: \.self) { count in
            Text("\(count)").tag(count)
          }
        }
        .frame(width: 140)
        .disabled(busy)
        .onChange(of: recentLimit) { _, _ in reloadAll(clearBanner: true) }
        Spacer()
      }
      List(plays) { play in
        HStack {
          VStack(alignment: .leading, spacing: 2) {
            Text("\(play.artistName) - \(play.trackName)").fontWeight(.medium)
            Text(
              "\(play.releaseName ?? "No album") · \(play.submissionClient) · \(play.playID)"
            )
            .font(.caption).foregroundStyle(.secondary)
          }
          Spacer()
          if let active = play.activeCorrection {
            Text(active.kind.uppercased())
              .font(.caption2.bold())
              .padding(.horizontal, 6).padding(.vertical, 2)
              .background(Color.orange.opacity(0.2))
              .clipShape(Capsule())
          }
          Button("Select") { selectPlay(play) }
        }
      }
      .frame(minHeight: 180)

      Form {
        HStack {
          TextField("Client", text: $client)
          TextField("Play ID (UUID)", text: $playID)
        }
        TextField("Artist Name", text: $artistName)
        TextField("Track Name", text: $trackName)
        HStack {
          TextField("Release / Album", text: $releaseName).disabled(clearReleaseName)
          Toggle("Clear release", isOn: $clearReleaseName)
        }
        TextField(
          "Additional Info JSON (optional)", text: $additionalInfoJSON,
          prompt: Text(#"{"ls_genre": "Indie"}"#))
        HStack {
          Button("Amend Play") { runAmend() }
            .buttonStyle(.borderedProminent)
            .disabled(busy)
          Button("Ignore Play", role: .destructive) { runIgnore() }
            .disabled(busy)
          Spacer()
        }
      }
      .formStyle(.grouped)
    }
  }

  private var correctionsTab: some View {
    List(corrections) { item in
      HStack {
        VStack(alignment: .leading, spacing: 2) {
          Text("\(item.kind.uppercased()) · \(item.submissionClient) · \(item.playID)")
            .fontWeight(.medium)
          if let summary = item.amendSummary {
            Text(summary).font(.caption).foregroundStyle(.primary)
          }
          Text("ID: \(item.id) · \(item.isActive ? "Active" : "Undone")")
            .font(.caption).foregroundStyle(.secondary)
        }
        Spacer()
        if item.isActive {
          Button("Undo") { runUndo(item.id) }.disabled(busy)
        }
      }
    }
  }

  private func selectPlay(_ play: StorePlay) {
    client = play.submissionClient
    playID = play.playID
    artistName = play.artistName
    trackName = play.trackName
    releaseName = play.releaseName ?? ""
    clearReleaseName = false
    additionalInfoJSON = ""
  }

  private func reloadAll(clearBanner: Bool) {
    guard let settings = state.controller.currentSettings else { return }
    inFlightCount += 1
    state.controller.runCommand(
      StorePlayEditCommands.recentPlaysCommand(settings: settings, limit: recentLimit)
    ) {
      outcome in
      let playsError = applyRecentPlays(outcome)
      state.controller.runCommand(
        StorePlayEditCommands.listCorrectionsCommand(settings: settings)
      ) { listOutcome in
        inFlightCount = max(0, inFlightCount - 1)
        let listError = applyCorrections(listOutcome)
        if let loadError = playsError ?? listError {
          statusMessage = loadError
          statusIsError = true
        } else if clearBanner {
          statusMessage = nil
          statusIsError = false
        }
      }
    }
  }

  private func applyRecentPlays(_ outcome: CommandOutcome) -> String? {
    if case .exited(0, let data, _) = outcome {
      do {
        plays = try StorePlaysSnapshot.decode(data).plays
        return nil
      } catch {
        return error.description
      }
    }
    if case .error(let err) = LinernotesCommandParser.message(for: outcome) { return err }
    return nil
  }

  private func applyCorrections(_ outcome: CommandOutcome) -> String? {
    if case .exited(0, let data, _) = outcome {
      do {
        corrections = try StoreCorrectionsSnapshot.decode(data).corrections
        return nil
      } catch {
        return error.description
      }
    }
    if case .error(let err) = LinernotesCommandParser.message(for: outcome) { return err }
    return nil
  }

  private func runAmend() {
    guard !busy, let settings = state.controller.currentSettings else { return }
    let draft = StoreAmendDraft(
      artistName: artistName, trackName: trackName, releaseName: releaseName,
      clearReleaseName: clearReleaseName, additionalInfoJSON: additionalInfoJSON)
    let result = StorePlayEditCommands.amendCommand(
      settings: settings, client: client, playID: playID, draft: draft)
    switch result {
    case .failure(let error):
      statusMessage = error.description
      statusIsError = true
    case .success(let command):
      executeMutation(command)
    }
  }

  private func runIgnore() {
    guard !busy, let settings = state.controller.currentSettings else { return }
    let result = StorePlayEditCommands.ignoreCommand(
      settings: settings, client: client, playID: playID)
    switch result {
    case .failure(let error):
      statusMessage = error.description
      statusIsError = true
    case .success(let command):
      executeMutation(command)
    }
  }

  private func runUndo(_ correctionID: String) {
    guard !busy, let settings = state.controller.currentSettings else { return }
    switch StorePlayEditCommands.undoCommand(settings: settings, correctionID: correctionID) {
    case .failure(let error):
      statusMessage = error.description
      statusIsError = true
    case .success(let command):
      executeMutation(command)
    }
  }

  private func executeMutation(_ command: Command) {
    inFlightCount += 1
    state.controller.runCommand(command) { outcome in
      inFlightCount = max(0, inFlightCount - 1)
      switch LinernotesCommandParser.message(for: outcome) {
      case .succeeded(let message):
        statusMessage = message
        statusIsError = false
        reloadAll(clearBanner: false)
      case .error(let message):
        statusMessage = message
        statusIsError = true
      }
    }
  }
}
