// Fetch, bulk, and cache-browser tabs for the Liner Notes window.
//
// Excluded from coverage as a real-host seam: SwiftUI/AppKit forms and browser over
// MonitorCore's tested `LinernotesActionCommands`, `LinernotesListSnapshot`, and
// `LinernotesShowSnapshot`.
import AppKit
import MonitorCore
import SwiftUI

import struct MenubarKitCore.Command

/// Bulk fetch, store catch-up (`watch --once`), and single-artist fetch tab.
struct LinernotesFetchTab: View {
  @ObservedObject var state: AppState
  let onStatus: (String, Bool) -> Void

  @State private var albumsFolder = ""
  @State private var retryFailed = false
  @State private var artistName = ""
  @State private var albumsText = ""
  @State private var mbid = ""
  @State private var runningLabel: String?
  @State private var outputLog = ""

  private var busy: Bool { runningLabel != nil }
  private var configured: Bool { state.controller.currentSettings != nil }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      Form {
        Section("Bulk Library Fetch") {
          HStack {
            TextField("Albums Folder (optional)", text: $albumsFolder)
            Button("Browse…") {
              if let picked = chooseLocalDirectory() { albumsFolder = picked }
            }
            .disabled(busy)
          }
          Toggle("Retry failed artists", isOn: $retryFailed).disabled(busy)
          Button("Run Bulk Fetch") { runBulk() }
            .buttonStyle(.borderedProminent)
            .disabled(busy || !configured)
        }

        Section("Listen Store Catch-Up") {
          Button("Catch Up from Store (watch --once)") { runWatchOnce() }
            .disabled(busy || !configured)
        }

        Section("Fetch Single Artist") {
          TextField("Artist", text: $artistName)
          VStack(alignment: .leading, spacing: 4) {
            Text("Albums (one per line, optional)").font(.caption).foregroundStyle(.secondary)
            TextEditor(text: $albumsText).frame(height: 56).border(Color.secondary.opacity(0.3))
          }
          TextField("MBID (optional)", text: $mbid)
          Button("Fetch Artist") { runFetchArtist() }
            .disabled(busy || !configured)
        }
      }
      .formStyle(.grouped)

      outputLogBox
    }
  }

  private var outputLogBox: some View {
    VStack(alignment: .leading, spacing: 4) {
      HStack {
        Text("Last Run Output").font(.caption).foregroundStyle(.secondary)
        if let runningLabel {
          ProgressView().controlSize(.small)
          Text("Running \(runningLabel)…").font(.caption).foregroundStyle(.secondary)
        }
        Spacer()
        if !outputLog.isEmpty {
          Button("Clear") { outputLog = "" }.buttonStyle(.borderless).font(.caption)
        }
      }
      ScrollView {
        Text(outputLog.isEmpty ? "No output yet." : outputLog)
          .font(.system(.caption, design: .monospaced))
          .foregroundStyle(outputLog.isEmpty ? .secondary : .primary)
          .frame(maxWidth: .infinity, alignment: .leading)
          .textSelection(.enabled)
          .padding(6)
      }
      .frame(height: 96)
      .background(Color(nsColor: .textBackgroundColor))
      .border(Color.secondary.opacity(0.3))
    }
  }

  private func runBulk() {
    guard let settings = state.controller.currentSettings else { return }
    let command = LinernotesActionCommands.bulkCommand(
      settings: settings, albums: albumsFolder, retryFailed: retryFailed)
    execute(command, label: "Bulk fetch")
  }

  private func runWatchOnce() {
    guard let settings = state.controller.currentSettings else { return }
    execute(LinernotesActionCommands.watchOnceCommand(settings: settings), label: "Store catch-up")
  }

  private func runFetchArtist() {
    guard let settings = state.controller.currentSettings else { return }
    let albumLines = albumsText.components(separatedBy: .newlines)
    switch LinernotesActionCommands.fetchCommand(
      settings: settings, artist: artistName, albums: albumLines, mbid: mbid
    ) {
    case .failure(let error):
      onStatus(error.description, true)
    case .success(let command):
      execute(command, label: "Fetch artist")
    }
  }

  private func execute(_ command: Command, label: String) {
    runningLabel = label
    outputLog = ""
    state.controller.runCommand(command) { outcome in
      runningLabel = nil
      outputLog = LinernotesActionCommands.formatOutputLog(outcome: outcome)
      let (message, isError) = LinernotesActionCommands.outcomeMessage(
        label: label, outcome: outcome)
      onStatus(message, isError)
    }
  }
}

/// Filterable cache browser backed by `linernotes list --json` and `linernotes show --json`.
struct LinernotesBrowseTab: View {
  @ObservedObject var state: AppState
  let onStatus: (String, Bool) -> Void

  @State private var kind: LinernotesBrowseKind = .all
  @State private var stateFilter: LinernotesBrowseState = .all
  @State private var query = ""
  @State private var snapshot: LinernotesListSnapshot?
  @State private var selectedID: String?
  @State private var detail: LinernotesShowSnapshot?
  @State private var loadingList = false
  @State private var loadingDetail = false
  @State private var listGeneration = 0
  @State private var showGeneration = 0

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      filterBar
      if state.controller.currentSettings == nil {
        Text("Configure Monitor in Setup & Doctor first.").foregroundStyle(.secondary)
        Spacer()
      } else {
        HSplitView {
          listPane.frame(minWidth: 250, idealWidth: 300)
          detailPane.frame(minWidth: 280, maxWidth: .infinity, maxHeight: .infinity)
        }
      }
    }
    .onAppear { if snapshot == nil { loadList() } }
  }

  private var filterBar: some View {
    HStack(spacing: 8) {
      Picker("Kind", selection: $kind) {
        ForEach(LinernotesBrowseKind.allCases) { item in Text(item.displayName).tag(item) }
      }.labelsHidden().frame(width: 100)
      Picker("State", selection: $stateFilter) {
        ForEach(LinernotesBrowseState.allCases) { item in Text(item.displayName).tag(item) }
      }.labelsHidden().frame(width: 110)
      TextField("Search cached notes…", text: $query).textFieldStyle(.roundedBorder)
        .onSubmit { loadList() }
      let cannotSearch = loadingList || state.controller.currentSettings == nil
      Button("Search") { loadList() }.disabled(cannotSearch)
    }
  }

  @ViewBuilder private var listPane: some View {
    if loadingList && snapshot == nil {
      ProgressView("Loading cache…").frame(maxWidth: .infinity, maxHeight: .infinity)
    } else if let snapshot, !snapshot.isEmpty {
      List {
        if !snapshot.artists.isEmpty {
          Section("Artists (\(snapshot.artists.count))") {
            ForEach(snapshot.artists) { item in
              let row = BrowseRowModel(
                id: item.id, title: item.artist, subtitle: nil,
                state: item.state, overridden: item.overridden)
              browseRow(row) { loadShow(id: item.id, artist: item.artist, album: nil, title: nil) }
            }
          }
        }
        if !snapshot.albums.isEmpty {
          Section("Albums (\(snapshot.albums.count))") {
            ForEach(snapshot.albums) { item in
              let row = BrowseRowModel(
                id: item.id, title: item.album, subtitle: item.artist,
                state: item.state, overridden: item.overridden)
              browseRow(row) {
                loadShow(id: item.id, artist: item.artist, album: item.album, title: nil)
              }
            }
          }
        }
        if !snapshot.songs.isEmpty {
          Section("Songs (\(snapshot.songs.count))") {
            ForEach(snapshot.songs) { item in
              let sub = item.album.map { "\(item.artist) · \($0)" } ?? item.artist
              let row = BrowseRowModel(
                id: item.id, title: item.title, subtitle: sub,
                state: item.state, overridden: item.overridden)
              browseRow(row) {
                loadShow(id: item.id, artist: item.artist, album: item.album, title: item.title)
              }
            }
          }
        }
      }
    } else {
      Text("No matching cache entries.").foregroundStyle(.secondary)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
  }

  private func browseRow(_ row: BrowseRowModel, action: @escaping () -> Void) -> some View {
    Button(action: action) {
      HStack {
        VStack(alignment: .leading, spacing: 2) {
          Text(row.title).fontWeight(selectedID == row.id ? .semibold : .regular).lineLimit(1)
          if let subtitle = row.subtitle {
            Text(subtitle).font(.caption).foregroundStyle(.secondary).lineLimit(1)
          }
        }
        Spacer()
        if row.overridden { Text("override").font(.caption2).foregroundStyle(.orange) }
        Text(row.state).font(.caption2).foregroundStyle(.secondary)
      }
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain).padding(.vertical, 2)
  }

  @ViewBuilder
  private var detailPane: some View {
    if loadingDetail {
      ProgressView("Loading details…").frame(maxWidth: .infinity, maxHeight: .infinity)
    } else if let detail {
      ScrollView {
        LinernotesShowDetailView(detail: detail)
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(12)
      }
    } else {
      Text("Select an entry to inspect its cached details.").foregroundStyle(.secondary)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
  }

  private func loadList() {
    guard let settings = state.controller.currentSettings else { return }
    listGeneration += 1
    showGeneration += 1
    loadingDetail = false
    let generation = listGeneration
    loadingList = true
    let command = LinernotesActionCommands.listCommand(
      settings: settings, kind: kind, state: stateFilter, query: query, limit: 0)
    state.controller.runCommand(command) { outcome in
      guard listGeneration == generation else { return }
      loadingList = false
      if case .exited(0, let output, _) = outcome {
        do { snapshot = try LinernotesListSnapshot.decode(output) } catch {
          onStatus(String(describing: error), true)
        }
      } else {
        let (msg, isErr) = LinernotesActionCommands.outcomeMessage(
          label: "List cache", outcome: outcome)
        onStatus(msg, isErr)
      }
    }
  }

  private func loadShow(id: String, artist: String, album: String?, title: String?) {
    guard let settings = state.controller.currentSettings else { return }
    showGeneration += 1
    let generation = showGeneration
    selectedID = id
    detail = nil
    loadingDetail = true
    let command = LinernotesActionCommands.showCommand(
      settings: settings, artist: artist, album: album, title: title)
    state.controller.runCommand(command) { outcome in
      guard selectedID == id, showGeneration == generation else { return }
      loadingDetail = false
      if case .exited(0, let output, _) = outcome {
        do { detail = try LinernotesShowSnapshot.decode(output) } catch {
          onStatus(String(describing: error), true)
        }
      } else {
        let (msg, isErr) = LinernotesActionCommands.outcomeMessage(
          label: "Show record", outcome: outcome)
        onStatus(msg, isErr)
      }
    }
  }
}

/// Display data for one row in the cache browser list.
private struct BrowseRowModel {
  let id, title: String
  let subtitle: String?
  let state: String
  let overridden: Bool
}

/// Detail panel rendering one `LinernotesShowSnapshot`.
private struct LinernotesShowDetailView: View {
  let detail: LinernotesShowSnapshot

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      HStack(alignment: .firstTextBaseline) {
        Text(heading).font(.headline)
        Spacer()
        Text("\(detail.kind) · \(detail.state)").font(.caption).foregroundStyle(.secondary)
      }
      if detail.kind != "artist" { labeledRow("Artist", value: detail.artist) }
      if detail.kind == "song", let album = detail.album, !album.isEmpty {
        labeledRow("Album", value: album)
      }
      if let year = detail.year { labeledRow("Year", value: String(year)) }
      if let mbid = detail.mbid, !mbid.isEmpty { labeledRow("MBID", value: mbid, monospaced: true) }
      if let url = detail.safePageURL {
        Button("Open Reference Page") { NSWorkspace.shared.open(url) }.controlSize(.small)
      }
      if let summary = detail.summary, !summary.isEmpty {
        Divider()
        Text("Summary").font(.caption.bold()).foregroundStyle(.secondary)
        Text(summary).textSelection(.enabled)
      }
      if let photo = detail.photo, !photo.isEmpty {
        Divider()
        labeledRow("Photo", value: photo, monospaced: true)
      }
      if let credit = detail.credit { creditSection(credit) }
      listSection("Tracks", items: detail.tracks)
      listSection("Writers", items: detail.writers)
      listSection("Producers", items: detail.producers)
      listSection("Featuring", items: detail.featuring)
    }
  }

  private var heading: String {
    if let title = detail.title, !title.isEmpty { return title }
    if let album = detail.album, !album.isEmpty { return album }
    return detail.artist
  }

  private func labeledRow(_ label: String, value: String, monospaced: Bool = false) -> some View {
    HStack(alignment: .top, spacing: 6) {
      Text("\(label):").font(.caption.bold()).foregroundStyle(.secondary)
      Text(value).font(monospaced ? .system(.caption, design: .monospaced) : .callout)
        .textSelection(.enabled)
    }
  }

  private func creditSection(_ credit: LinernotesShowCredit) -> some View {
    VStack(alignment: .leading, spacing: 2) {
      Text("Photo Credit").font(.caption.bold()).foregroundStyle(.secondary)
      let licenseText =
        credit.nonfree && credit.license != "non-free"
        ? "\(credit.license) (non-free)" : credit.license
      Text("\(licenseText) · \(credit.author)").font(.caption).textSelection(.enabled)
      if !credit.sourceURL.isEmpty {
        Text(credit.sourceURL).font(.caption2).foregroundStyle(.secondary).textSelection(.enabled)
      }
    }
  }

  @ViewBuilder
  private func listSection(_ title: String, items: [String]?) -> some View {
    if let items, !items.isEmpty {
      Divider()
      Text("\(title) (\(items.count))").font(.caption.bold()).foregroundStyle(.secondary)
      Text(items.joined(separator: ", ")).font(.callout).textSelection(.enabled)
    }
  }
}

/// Present a native single-directory chooser dialog.
@MainActor
private func chooseLocalDirectory() -> String? {
  let panel = NSOpenPanel()
  panel.canChooseFiles = false
  panel.canChooseDirectories = true
  panel.allowsMultipleSelection = false
  return panel.runModal() == .OK ? panel.url?.path : nil
}
