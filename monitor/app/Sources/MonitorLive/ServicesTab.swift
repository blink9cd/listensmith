// Services management tab inside Setup & Doctor: install/update and uninstall
// Store, Liner Notes, Relay, and Monitor through the tested `ServiceCommands` builders.
//
// Excluded from coverage as a real-host seam: SwiftUI and AppKit pickers only.
import AppKit
import MenubarKitCore
import MonitorCore
import SwiftUI

/// SwiftUI tab for installing, updating, and uninstalling Listensmith services.
struct ServicesTab: View {
  @ObservedObject var state: AppState
  @State private var selectedRole: ServiceRole = .store
  @State private var storeDraft = StoreServiceDraft()
  @State private var linernotesDraft = LinernotesServiceDraft()
  @State private var relayDraft = RelayServiceDraft()
  @State private var monitorDraft = MonitorServiceDraft()
  @State private var appleMusicDraft = AppleMusicServiceDraft()
  @State private var spotifyDraft = SpotifyServiceDraft()
  @State private var podcastsDraft = PodcastsServiceDraft()
  @State private var running = false
  @State private var statusMessage: String?
  @State private var statusIsError = false
  @State private var outputLog = ""
  @State private var confirmUninstall = false

  var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      Picker("Service", selection: $selectedRole) {
        ForEach(ServiceRole.allCases) { role in
          Text(role.displayName).tag(role)
        }
      }
      .pickerStyle(.segmented)

      Form {
        roleFields
      }
      .formStyle(.grouped)

      if selectedRole.isManagedService {
        HStack {
          Button("Uninstall", role: .destructive) {
            confirmUninstall = true
          }
          .disabled(running || state.controller.currentSettings == nil)

          Spacer()

          if running {
            ProgressView().controlSize(.small)
          }

          Button("Install / Update") {
            runInstall()
          }
          .buttonStyle(.borderedProminent)
          .disabled(running || state.controller.currentSettings == nil)
        }
      }

      if let statusMessage {
        Text(statusMessage)
          .font(.callout)
          .foregroundStyle(statusIsError ? Color.red : Color.green)
          .textSelection(.enabled)
      }

      outputSection
    }
    .padding(16)
    .alert("Uninstall \(selectedRole.displayName)?", isPresented: $confirmUninstall) {
      Button("Cancel", role: .cancel) {}
      Button("Uninstall", role: .destructive) {
        runUninstall()
      }
    } message: {
      Text("Unloads the \(selectedRole.displayName) background service. Existing data is kept.")
    }
  }

  @ViewBuilder
  private var roleFields: some View {
    switch selectedRole {
    case .store:
      folderRow(
        label: "Export destination", text: $storeDraft.exportDestination,
        placeholder: "Optional export folder")
      folderRow(
        label: "Data directory", text: $storeDraft.dataDir,
        placeholder: "Optional data folder")
      TextField("Port (optional)", text: $storeDraft.portText, prompt: Text("1–65535"))
        .textFieldStyle(.roundedBorder)
      TextField("Export time (optional)", text: $storeDraft.exportTime, prompt: Text("HH:MM"))
        .textFieldStyle(.roundedBorder)

    case .linernotes:
      folderRow(
        label: "Albums folder", text: $linernotesDraft.albumsDir,
        placeholder: "Optional albums folder")
      Toggle("Install daily background check (--daily)", isOn: $linernotesDraft.daily)

    case .relay:
      VStack(alignment: .leading, spacing: 4) {
        HStack {
          Text("Music roots (one folder per line)")
          Spacer()
          Button("Add Folder…") {
            if let picked = choosePath(directories: true) {
              appendMusicRoot(picked)
            }
          }
        }
        TextEditor(text: $relayDraft.musicRootsText)
          .font(.system(.body, design: .monospaced))
          .frame(minHeight: 68, maxHeight: 96)
          .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.secondary.opacity(0.3)))
      }
      TextField("Local name (optional)", text: $relayDraft.localName, prompt: Text("Bonjour name"))
        .textFieldStyle(.roundedBorder)
      Picker("Bind address", selection: $relayDraft.bindMode) {
        ForEach(RelayBindMode.allCases) { mode in
          Text(mode.displayName).tag(mode)
        }
      }
      fileRow(
        label: "Scrobbler script (optional)", text: $relayDraft.scrobblerPath,
        placeholder: "/path/to/scrobbler.py")

    case .monitor:
      fileRow(
        label: "Scrobbler script (optional)", text: $monitorDraft.scrobblerPath,
        placeholder: "/path/to/scrobbler.py")
      Text("Monitor install builds and signs the app bundle and may take several minutes.")
        .font(.caption)
        .foregroundStyle(.secondary)

    case .appleMusic:
      TextField(
        "Store port (optional)", text: $appleMusicDraft.storePortText,
        prompt: Text("47831 (1–65535)")
      )
      .textFieldStyle(.roundedBorder)
      TextField(
        "Relay port (optional)", text: $appleMusicDraft.relayPortText,
        prompt: Text("47832 (1–65535)")
      )
      .textFieldStyle(.roundedBorder)
      HStack(spacing: 8) {
        Button("Open Automation Settings") {
          SystemActions.openAutomationSettings()
        }
        Button("Reveal App in Finder") {
          SystemActions.revealInFinder(state.appleMusicAppBundle)
        }
        .disabled(!FileManager.default.fileExists(atPath: state.appleMusicAppBundle.path))
      }
      Text(
        "Apple Music adapter install builds and signs Listensmith Apple Music.app and loads its user agent."
      )
      .font(.caption)
      .foregroundStyle(.secondary)

    case .spotify:
      TextField(
        "Store port (optional)", text: $spotifyDraft.storePortText,
        prompt: Text("47831 (1–65535)")
      )
      .textFieldStyle(.roundedBorder)
      TextField(
        "Relay port (optional)", text: $spotifyDraft.relayPortText,
        prompt: Text("47832 (1–65535)")
      )
      .textFieldStyle(.roundedBorder)
      Text(
        "Spotify adapter install builds and signs Listensmith Spotify.app and loads its user agent."
      )
      .font(.caption)
      .foregroundStyle(.secondary)

    case .podcasts:
      TextField(
        "Store port (optional)", text: $podcastsDraft.storePortText,
        prompt: Text("47831 (1–65535)")
      )
      .textFieldStyle(.roundedBorder)
      TextField(
        "Relay port (optional)", text: $podcastsDraft.relayPortText,
        prompt: Text("47832 (1–65535)")
      )
      .textFieldStyle(.roundedBorder)
      HStack(spacing: 8) {
        Button("Open Full Disk Access Settings") {
          SystemActions.openFullDiskAccessSettings()
        }
        Button("Reveal App in Finder") {
          SystemActions.revealInFinder(state.podcastsAppBundle)
        }
        .disabled(!FileManager.default.fileExists(atPath: state.podcastsAppBundle.path))
      }
      Text(
        "Podcasts adapter install builds and signs Listensmith Podcasts.app and loads its user agent."
      )
      .font(.caption)
      .foregroundStyle(.secondary)

    case .youtubeMusic:
      Text("Chrome / Chromium Extension Setup")
        .font(.headline)
      Text(
        "1. Open chrome://extensions and enable Developer mode.\n"
          + "2. Click Load unpacked and select ytm_adapter/extension.\n"
          + "3. Open extension Options, paste your store token, and click Test connection."
      )
      .font(.callout)
      .foregroundStyle(.secondary)
      if let extensionURL = state.controller.currentSettings.map(
        ServiceCommands.youtubeMusicExtensionURL
      ) {
        Button("Reveal Extension Folder in Finder") {
          SystemActions.revealInFinder(extensionURL)
        }
        .disabled(!FileManager.default.fileExists(atPath: extensionURL.path))
      } else {
        Button("Reveal Extension Folder in Finder") {}
          .disabled(true)
      }
    }
  }

  private var outputSection: some View {
    VStack(alignment: .leading, spacing: 4) {
      Text("Command Output").font(.headline)
      ScrollView {
        Text(verbatim: outputLog.isEmpty ? "No service command run yet." : outputLog)
          .font(.system(.caption, design: .monospaced))
          .foregroundStyle(outputLog.isEmpty ? .secondary : .primary)
          .textSelection(.enabled)
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(8)
      }
      .frame(minHeight: 96)
      .background(Color(nsColor: .textBackgroundColor))
      .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.secondary.opacity(0.25)))
    }
  }
}

extension ServicesTab {
  private func folderRow(label: String, text: Binding<String>, placeholder: String) -> some View {
    HStack {
      TextField(label, text: text, prompt: Text(placeholder))
        .textFieldStyle(.roundedBorder)
      Button("Browse…") {
        if let picked = choosePath(directories: true) {
          text.wrappedValue = picked
        }
      }
    }
  }

  private func fileRow(label: String, text: Binding<String>, placeholder: String) -> some View {
    HStack {
      TextField(label, text: text, prompt: Text(placeholder))
        .textFieldStyle(.roundedBorder)
      Button("Browse…") {
        if let picked = choosePath(directories: false) {
          text.wrappedValue = picked
        }
      }
    }
  }

  private func choosePath(directories: Bool) -> String? {
    let panel = NSOpenPanel()
    panel.canChooseFiles = !directories
    panel.canChooseDirectories = directories
    panel.allowsMultipleSelection = false
    return panel.runModal() == .OK ? panel.url?.path : nil
  }

  private func appendMusicRoot(_ path: String) {
    let existing = relayDraft.musicRootsText.trimmingCharacters(in: .whitespacesAndNewlines)
    relayDraft.musicRootsText = existing.isEmpty ? path : "\(existing)\n\(path)"
  }

  private func runInstall() {
    guard let settings = state.controller.currentSettings else {
      statusIsError = true
      statusMessage = "Save Monitor settings first before managing services."
      return
    }
    guard let built = installCommand(settings: settings) else { return }
    switch built {
    case .failure(let error):
      statusIsError = true
      statusMessage = error.message
    case .success(let command):
      execute(command, label: "\(selectedRole.displayName) install")
    }
  }

  private func installCommand(settings: MonitorSettings) -> Result<Command, ServiceCommandError>? {
    switch selectedRole {
    case .store: ServiceCommands.storeInstall(settings: settings, draft: storeDraft)
    case .linernotes:
      ServiceCommands.linernotesInstall(settings: settings, draft: linernotesDraft)
    case .relay: ServiceCommands.relayInstall(settings: settings, draft: relayDraft)
    case .monitor: ServiceCommands.monitorInstall(settings: settings, draft: monitorDraft)
    case .appleMusic:
      ServiceCommands.appleMusicInstall(settings: settings, draft: appleMusicDraft)
    case .spotify: ServiceCommands.spotifyInstall(settings: settings, draft: spotifyDraft)
    case .podcasts: ServiceCommands.podcastsInstall(settings: settings, draft: podcastsDraft)
    case .youtubeMusic: nil
    }
  }

  private func runUninstall() {
    guard let settings = state.controller.currentSettings else {
      statusIsError = true
      statusMessage = "Save Monitor settings first before managing services."
      return
    }
    let command: Command? =
      switch selectedRole {
      case .store: ServiceCommands.storeUninstall(settings: settings)
      case .linernotes: ServiceCommands.linernotesUninstall(settings: settings)
      case .relay: ServiceCommands.relayUninstall(settings: settings)
      case .monitor: ServiceCommands.monitorUninstall(settings: settings)
      case .appleMusic: ServiceCommands.appleMusicUninstall(settings: settings)
      case .spotify: ServiceCommands.spotifyUninstall(settings: settings)
      case .podcasts: ServiceCommands.podcastsUninstall(settings: settings)
      case .youtubeMusic: nil
      }
    guard let command else { return }
    execute(command, label: "\(selectedRole.displayName) uninstall")
  }

  private func execute(_ command: Command, label: String) {
    running = true
    statusIsError = false
    statusMessage = "Running \(label)…"
    outputLog = ""
    state.controller.runCommand(command) { outcome in
      running = false
      let summary = ServiceCommands.outcomeMessage(label: label, outcome: outcome)
      statusIsError = !summary.succeeded
      statusMessage = summary.message
      outputLog = summary.output
      state.controller.refreshHealth()
    }
  }
}
