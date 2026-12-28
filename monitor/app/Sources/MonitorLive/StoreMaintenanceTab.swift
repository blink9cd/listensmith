// Import, Export, and Contract Validation tab for the Store window.
//
// Excluded from coverage as a real-host seam: SwiftUI/AppKit form and file pickers over
// MonitorCore's tested `StoreMaintenanceCommands`.
import AppKit
import MonitorCore
import SwiftUI
import UniformTypeIdentifiers

import struct MenubarKitCore.Command

/// Store maintenance tab: import records/baselines/exports, validate JSON records, and export.
struct StoreMaintenanceTab: View {
  @ObservedObject var state: AppState
  let onDidImport: () -> Void

  @State private var importPath = ""
  @State private var validatePath = ""
  @State private var exportIfDue = false
  @State private var runningAction: String?
  @State private var statusMessage: String?
  @State private var statusIsError = false
  @State private var validationResult: ContractValidationResult?
  @State private var outputLog = ""

  private var busy: Bool { runningAction != nil }

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 14) {
        if let statusMessage {
          HStack(spacing: 8) {
            if busy { ProgressView().controlSize(.small) }
            Text(statusMessage)
              .font(.callout)
              .foregroundStyle(statusIsError ? .red : .green)
              .textSelection(.enabled)
          }
        }

        GroupBox("Import Records / Baselines / Export") {
          VStack(alignment: .leading, spacing: 8) {
            HStack {
              TextField(
                "File or folder path", text: $importPath,
                prompt: Text("/path/to/records-or-export.json")
              )
              .textFieldStyle(.roundedBorder)
              Button("Browse…") {
                if let picked = chooseImportTarget() { importPath = picked }
              }
              .disabled(busy)
            }
            HStack {
              Button("Import into Store") { runImport() }
                .buttonStyle(.borderedProminent)
                .disabled(busy)
              Spacer()
            }
          }
          .padding(.top, 4)
        }

        GroupBox("Validate Record File") {
          VStack(alignment: .leading, spacing: 8) {
            HStack {
              TextField(
                "JSON record path", text: $validatePath,
                prompt: Text("/path/to/record.json")
              )
              .textFieldStyle(.roundedBorder)
              Button("Browse…") {
                if let picked = chooseJSONFile() { validatePath = picked }
              }
              .disabled(busy)
            }
            HStack {
              Button("Validate Record") { runValidate() }
                .disabled(busy)
              Spacer()
            }
            validationResultView
          }
          .padding(.top, 4)
        }

        GroupBox("Export Store") {
          VStack(alignment: .leading, spacing: 8) {
            Toggle("Skip if already exported today (--if-due)", isOn: $exportIfDue)
              .disabled(busy)
            HStack {
              Button("Export Store Now") { runExport() }
                .disabled(busy)
              Spacer()
            }
          }
          .padding(.top, 4)
        }

        GroupBox("Command Output") {
          ScrollView {
            Text(
              verbatim: outputLog.isEmpty
                ? "Run an import, validation, or export command to view output here."
                : outputLog
            )
            .font(.system(.caption, design: .monospaced))
            .foregroundStyle(outputLog.isEmpty ? .secondary : .primary)
            .textSelection(.enabled)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(6)
          }
          .frame(minHeight: 110, maxHeight: 180)
        }
      }
      .padding(8)
    }
  }

  @ViewBuilder
  private var validationResultView: some View {
    if let validationResult {
      switch validationResult {
      case .valid:
        HStack(spacing: 6) {
          Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
          Text("Valid record").font(.callout).foregroundStyle(.green)
        }
      case .invalid(let findings):
        VStack(alignment: .leading, spacing: 4) {
          HStack(spacing: 6) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
            Text("\(findings.count) contract finding(s)").font(.callout.weight(.medium))
          }
          ForEach(Array(findings.enumerated()), id: \.offset) { _, finding in
            Text(verbatim: finding.displayLine)
              .font(.system(.caption, design: .monospaced))
              .textSelection(.enabled)
          }
        }
      case .error(let message):
        HStack(spacing: 6) {
          Image(systemName: "xmark.octagon.fill").foregroundStyle(.red)
          Text(message).font(.callout).foregroundStyle(.red).textSelection(.enabled)
        }
      }
    }
  }

  private func runImport() {
    guard !busy, let settings = state.controller.currentSettings else { return }
    switch StoreMaintenanceCommands.importCommand(settings: settings, path: importPath) {
    case .failure(let error):
      statusMessage = error.description
      statusIsError = true
    case .success(let command):
      runMaintenance(command, action: "Import", refreshOnSuccess: true)
    }
  }

  private func runExport() {
    guard !busy, let settings = state.controller.currentSettings else { return }
    let command = StoreMaintenanceCommands.exportCommand(settings: settings, ifDue: exportIfDue)
    runMaintenance(command, action: "Export", refreshOnSuccess: false)
  }

  private func runValidate() {
    guard !busy, let settings = state.controller.currentSettings else { return }
    switch StoreMaintenanceCommands.validateRecordCommand(settings: settings, path: validatePath) {
    case .failure(let error):
      validationResult = nil
      statusMessage = error.description
      statusIsError = true
    case .success(let command):
      runningAction = "Validate"
      validationResult = nil
      statusMessage = "Validating record…"
      statusIsError = false
      state.controller.runCommand(command) { outcome in
        runningAction = nil
        let decoded = StoreMaintenanceCommands.decodeValidationFindings(outcome)
        validationResult = decoded
        switch decoded {
        case .valid:
          statusMessage = "Valid record."
          statusIsError = false
          outputLog = "valid"
        case .invalid(let findings):
          statusMessage = "Validation found \(findings.count) issue(s)."
          statusIsError = true
          outputLog = findings.map(\.displayLine).joined(separator: "\n")
        case .error(let message):
          statusMessage = message
          statusIsError = true
          outputLog = message
        }
      }
    }
  }

  private func runMaintenance(_ command: Command, action: String, refreshOnSuccess: Bool) {
    runningAction = action
    statusMessage = "\(action) running…"
    statusIsError = false
    state.controller.runCommand(command) { outcome in
      runningAction = nil
      let formatted = StoreMaintenanceCommands.formatOutcome(outcome, action: action)
      statusMessage = formatted.summary
      statusIsError = !formatted.succeeded
      outputLog = formatted.logText
      if formatted.succeeded, refreshOnSuccess {
        onDidImport()
      }
    }
  }

  private func chooseImportTarget() -> String? {
    let panel = NSOpenPanel()
    panel.canChooseFiles = true
    panel.canChooseDirectories = true
    panel.allowsMultipleSelection = false
    return panel.runModal() == .OK ? panel.url?.path : nil
  }

  private func chooseJSONFile() -> String? {
    let panel = NSOpenPanel()
    panel.canChooseFiles = true
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    panel.allowedContentTypes = [.json]
    return panel.runModal() == .OK ? panel.url?.path : nil
  }
}
