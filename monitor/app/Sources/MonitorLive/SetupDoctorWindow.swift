// In-app Setup & Doctor window: replaces the dead-end unconfigured screen with guided
// configuration, live preflight checks, atomic settings writes, and hot-reload.
//
// Excluded from coverage as a real-host seam: SwiftUI/AppKit window over MonitorCore's
// tested `SetupDoctor` and `MonitorController`.
import AppKit
import MonitorCore
import SwiftUI

/// Opens and reuses the single Setup & Doctor window.
@MainActor
final class SetupDoctorWindowController {
  /// Shared window controller.
  static let shared = SetupDoctorWindowController()
  /// Initial window dimensions.
  static let size = NSSize(width: 600, height: 600)

  private var window: NSWindow?

  /// Show the Setup & Doctor window in front.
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
    window.title = "\(Layout.displayName) Setup & Doctor"
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(rootView: SetupDoctorView(state: state))
    window.center()
    return window
  }
}

/// Setup & Doctor window: Monitor settings/doctor preflight and Services management tabs.
struct SetupDoctorView: View {
  @ObservedObject var state: AppState

  var body: some View {
    TabView {
      MonitorSettingsDoctorTab(state: state)
        .tabItem { Text("Monitor Settings & Doctor") }
      ServicesTab(state: state)
        .tabItem { Text("Services") }
    }
    .frame(minWidth: 540, minHeight: 520)
  }
}

/// Guided configuration form and live Doctor preflight checklist.
private struct MonitorSettingsDoctorTab: View {
  @ObservedObject var state: AppState
  @State private var draft: SetupDraft
  @State private var feedback: String?
  @State private var feedbackIsError = false

  init(state: AppState) {
    self.state = state
    _draft = State(initialValue: SetupDraft(from: state.controller.currentSettings))
  }

  private var checks: [DoctorCheckItem] {
    SetupDoctor.preflightChecks(
      draft: draft, settingsPath: state.settingsPath, prober: state.fileProber)
  }

  private var canSave: Bool {
    !checks.contains { $0.status == .fail }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      headerBanner
      Form {
        pathRow(label: "Python interpreter", text: $draft.python, placeholder: "/path/to/python3")
        pathRow(
          label: "Listensmith script", text: $draft.listensmith,
          placeholder: "/path/to/listensmith.py")
        pathRow(
          label: "Scrobbler script (optional)", text: $draft.scrobbler,
          placeholder: "Leave blank if unused")
        TextField("Relay URL", text: $draft.relayURL, prompt: Text(SetupDraft.defaultRelayURL))
          .textFieldStyle(.roundedBorder)
      }
      .formStyle(.grouped)

      Text("Doctor Preflight").font(.headline)
      List(checks) { item in
        HStack(alignment: .top, spacing: 8) {
          Image(systemName: symbol(for: item.status))
            .foregroundStyle(color(for: item.status))
          VStack(alignment: .leading, spacing: 2) {
            Text(item.title).fontWeight(.medium)
            Text(item.detail).font(.caption).foregroundStyle(.secondary)
          }
        }
      }
      .frame(minHeight: 160)

      if let feedback {
        Text(feedback)
          .font(.callout)
          .foregroundStyle(feedbackIsError ? .red : .green)
      }

      HStack {
        Button("Reload Current") {
          draft = SetupDraft(from: state.controller.currentSettings)
          feedback = nil
        }
        Spacer()
        Button("Save & Connect") {
          saveDraft()
        }
        .buttonStyle(.borderedProminent)
        .disabled(!canSave)
      }
    }
    .padding(16)
  }

  @ViewBuilder
  private var headerBanner: some View {
    if let problem = state.controller.settingsProblem {
      let text: String =
        switch problem {
        case .missing: "Monitor is not configured yet. Complete the fields below to connect."
        case .invalid(let reason): "Existing settings could not be read: \(reason)"
        }
      HStack(spacing: 8) {
        Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
        Text(text).font(.callout)
      }
    } else {
      HStack(spacing: 8) {
        Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        Text("Monitor is configured and connected. Edit settings or verify health below.")
          .font(.callout)
      }
    }
  }

  private func pathRow(label: String, text: Binding<String>, placeholder: String) -> some View {
    HStack {
      TextField(label, text: text, prompt: Text(placeholder))
        .textFieldStyle(.roundedBorder)
      Button("Browse…") {
        if let picked = chooseFile() {
          text.wrappedValue = picked
        }
      }
    }
  }

  private func chooseFile() -> String? {
    let panel = NSOpenPanel()
    panel.canChooseFiles = true
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    return panel.runModal() == .OK ? panel.url?.path : nil
  }

  private func saveDraft() {
    let result = SetupDoctor.save(
      draft: draft, settingsPath: state.settingsPath, prober: state.fileProber,
      writer: state.settingsWriter)
    switch result {
    case .saved(let settings):
      state.controller.applySettings(settings)
      feedback = "Settings saved atomically and Monitor connected."
      feedbackIsError = false
    case .failed(let message):
      feedback = message
      feedbackIsError = true
    }
  }

  private func symbol(for status: DoctorCheckStatus) -> String {
    switch status {
    case .pass: "checkmark.circle.fill"
    case .warning: "exclamationmark.triangle.fill"
    case .fail: "xmark.octagon.fill"
    }
  }

  private func color(for status: DoctorCheckStatus) -> Color {
    switch status {
    case .pass: .green
    case .warning: .orange
    case .fail: .red
    }
  }
}
