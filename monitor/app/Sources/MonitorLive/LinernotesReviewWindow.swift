// Interactive Liner Notes Review & Override window: replaces `linernotes override` and
// hand-editing `overrides.toml`.
//
// Excluded from coverage as a real-host seam: SwiftUI/AppKit window over MonitorCore's
// tested `LinernotesReviewSnapshot` and `LinernotesOverrideCommands`.
import AppKit
import MonitorCore
import SwiftUI

/// Opens and reuses the single Liner Notes window.
@MainActor
final class LinernotesReviewWindowController {
  /// Shared window controller.
  static let shared = LinernotesReviewWindowController()
  /// Initial window dimensions.
  static let size = NSSize(width: 760, height: 600)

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
    window.title = "Liner Notes"
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(rootView: LinernotesReviewView(state: state))
    window.center()
    return window
  }
}

/// Interactive review queue and manual override editor for `linernotes`.
struct LinernotesReviewView: View {
  @ObservedObject var state: AppState
  @State private var snapshot: LinernotesReviewSnapshot?
  @State private var filterText = ""
  @State private var inFlightCount = 0
  @State private var statusMessage: String?
  @State private var statusIsError = false

  private var busy: Bool { inFlightCount > 0 }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Text("Liner Notes").font(.headline)
        Spacer()
        Button("Refresh") { loadReview(clearBanner: true) }.disabled(busy)
      }
      if let statusMessage {
        Text(statusMessage)
          .font(.callout)
          .foregroundStyle(statusIsError ? .red : .green)
      }
      TabView {
        reviewQueueTab.tabItem { Text("Review Queue") }
        ManualOverrideTab(
          busy: busy,
          onSubmit: { action, cleanup in applyOverride(action, cleanupFile: cleanup) },
          onError: { message in
            statusMessage = message
            statusIsError = true
          }
        )
        .tabItem { Text("Manual Override") }
        LinernotesFetchTab(state: state) { message, isError in
          statusMessage = message
          statusIsError = isError
        }
        .tabItem { Text("Fetch & Bulk") }
        LinernotesBrowseTab(state: state) { message, isError in
          statusMessage = message
          statusIsError = isError
        }
        .tabItem { Text("Browse Cache") }
      }
    }
    .padding(14)
    .frame(minWidth: 600, minHeight: 480)
    .onAppear { loadReview(clearBanner: true) }
  }

  @ViewBuilder
  private var reviewQueueTab: some View {
    if state.controller.currentSettings == nil {
      Text("Configure Monitor in Setup & Doctor first.").foregroundStyle(.secondary)
    } else if busy && snapshot == nil {
      ProgressView("Loading review queue…")
    } else if let snapshot, !snapshot.isEmpty {
      let filtered = snapshot.filtered(by: filterText)
      VStack(alignment: .leading, spacing: 8) {
        HStack(alignment: .top, spacing: 8) {
          Image(systemName: "info.circle").foregroundStyle(.secondary)
          Text(LinernotesReviewDisplay.queueExplanation)
            .font(.callout)
            .foregroundStyle(.secondary)
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 8))

        HStack(spacing: 6) {
          Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
          TextField("Filter queue…", text: $filterText)
            .textFieldStyle(.roundedBorder)
          if !filterText.isEmpty {
            Button {
              filterText = ""
            } label: {
              Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
            }
            .buttonStyle(.plain)
            .help("Clear filter")
          }
        }

        if filtered.isEmpty {
          Text("No matching items in the review queue.")
            .foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center)
        } else {
          List {
            if !filtered.artists.isEmpty {
              Section("Artists (\(filtered.artists.count))") {
                ForEach(filtered.artists) { artist in artistRow(artist) }
              }
            }
            if !filtered.covers.isEmpty {
              Section("Missed Covers (\(filtered.covers.count))") {
                ForEach(filtered.covers) { cover in coverRow(cover) }
              }
            }
            if !filtered.albums.isEmpty {
              Section("Albums (\(filtered.albums.count))") {
                ForEach(filtered.albums) { album in albumRow(album) }
              }
            }
            if !filtered.songs.isEmpty {
              Section("Songs (\(filtered.songs.count))") {
                ForEach(filtered.songs) { song in songRow(song) }
              }
            }
          }
        }
      }
    } else {
      Text("Nothing waiting for review.").foregroundStyle(.secondary)
    }
  }

  private func artistRow(_ artist: ReviewArtist) -> some View {
    VStack(alignment: .leading, spacing: 6) {
      HStack {
        Text(artist.name).fontWeight(.semibold)
        Text(
          "(\(LinernotesReviewDisplay.formatReason(artist.reason, candidateCount: artist.candidates.count)))"
        )
        .font(.caption)
        .foregroundStyle(.secondary)
        Spacer()
        Button("Skip") { applyOverride(.artistNoMatch(artist: artist.name)) }
          .disabled(busy)
      }
      ForEach(artist.candidates) { candidate in
        HStack {
          VStack(alignment: .leading) {
            Text(
              candidate.disambiguation.isEmpty
                ? candidate.name : "\(candidate.name) (\(candidate.disambiguation))")
            if !candidate.matchedAlbums.isEmpty {
              Text("Matched: \(candidate.matchedAlbums.joined(separator: ", "))")
                .font(.caption).foregroundStyle(.secondary)
            }
          }
          Spacer()
          musicBrainzButton(kind: .artist, mbid: candidate.mbid)
          Button("Select Match") {
            applyOverride(.artistMBID(artist: artist.name, mbid: candidate.mbid))
          }
          .disabled(busy)
        }
      }
    }
    .padding(.vertical, 4)
  }

  private func coverRow(_ cover: ReviewCover) -> some View {
    HStack {
      VStack(alignment: .leading) {
        Text("\(cover.artist ?? "?") / \(cover.album ?? "?")").fontWeight(.semibold)
        Text("\(cover.key) · \(cover.reason)").font(.caption).foregroundStyle(.secondary)
      }
      Spacer()
      Button("Choose Image…") {
        if let picked = chooseLocalFile() {
          applyOverride(.coverImage(coverKey: cover.key, filePath: picked))
        }
      }
      .disabled(busy)
    }
  }

  private func albumRow(_ album: ReviewAlbum) -> some View {
    VStack(alignment: .leading, spacing: 6) {
      HStack {
        Text("\(album.artist) / \(album.album)").fontWeight(.semibold)
        Text(
          "(\(LinernotesReviewDisplay.formatReason(album.reason, candidateCount: album.candidates.count)))"
        )
        .font(.caption)
        .foregroundStyle(.secondary)
        Spacer()
        Button("Skip") {
          applyOverride(.albumNoMatch(artist: album.artist, album: album.album))
        }
        .disabled(busy)
      }
      ForEach(album.candidates) { candidate in
        HStack {
          Text(candidate.label)
          Spacer()
          musicBrainzButton(kind: .releaseGroup, mbid: candidate.mbid)
          Button("Select Match") {
            applyOverride(
              .albumMBID(artist: album.artist, album: album.album, mbid: candidate.mbid))
          }
          .disabled(busy)
        }
      }
    }
    .padding(.vertical, 4)
  }

  private func songRow(_ song: ReviewSong) -> some View {
    VStack(alignment: .leading, spacing: 6) {
      HStack {
        Text("\(song.artist) / \(song.title)").fontWeight(.semibold)
        Text(
          "(\(LinernotesReviewDisplay.formatReason(song.reason, candidateCount: song.candidates.count)))"
        )
        .font(.caption)
        .foregroundStyle(.secondary)
        Spacer()
        Button("Skip") {
          applyOverride(.songNoMatch(artist: song.artist, title: song.title, album: song.album))
        }
        .disabled(busy)
      }
      ForEach(song.candidates) { candidate in
        HStack {
          Text(candidate.label)
          Spacer()
          musicBrainzButton(kind: .recording, mbid: candidate.mbid)
          Button("Select Match") {
            applyOverride(
              .songMBID(
                artist: song.artist, title: song.title, album: song.album, mbid: candidate.mbid))
          }
          .disabled(busy)
        }
      }
    }
    .padding(.vertical, 4)
  }
}

extension LinernotesReviewView {
  @ViewBuilder
  private func musicBrainzButton(kind: MusicBrainzEntityKind, mbid: String) -> some View {
    if let url = LinernotesReviewDisplay.musicBrainzURL(kind: kind, mbid: mbid) {
      Button {
        NSWorkspace.shared.open(url)
      } label: {
        Label("View", systemImage: "arrow.up.right.square")
      }
      .buttonStyle(.borderless)
      .help("Open on MusicBrainz")
    }
  }

  private func loadReview(clearBanner: Bool) {
    guard let settings = state.controller.currentSettings else { return }
    inFlightCount += 1
    state.controller.runCommand(settings.linernotesReviewCommand()) { outcome in
      inFlightCount = max(0, inFlightCount - 1)
      switch outcome {
      case .exited(0, let output, _):
        do {
          snapshot = try LinernotesReviewSnapshot.decode(output)
          if clearBanner {
            statusMessage = nil
            statusIsError = false
          }
        } catch {
          statusMessage = "Could not read review queue."
          statusIsError = true
        }
      default:
        if case .error(let err) = LinernotesCommandParser.message(for: outcome) {
          statusMessage = err
          statusIsError = true
        }
      }
    }
  }

  private func applyOverride(_ action: LinernotesOverrideAction, cleanupFile: URL? = nil) {
    guard !busy, let settings = state.controller.currentSettings else {
      if let cleanupFile { try? FileManager.default.removeItem(at: cleanupFile) }
      return
    }
    switch LinernotesOverrideCommands.command(settings: settings, action: action) {
    case .failure(let error):
      if let cleanupFile { try? FileManager.default.removeItem(at: cleanupFile) }
      statusMessage = error.description
      statusIsError = true
    case .success(let command):
      inFlightCount += 1
      state.controller.runCommand(command) { outcome in
        if let cleanupFile { try? FileManager.default.removeItem(at: cleanupFile) }
        inFlightCount = max(0, inFlightCount - 1)
        switch LinernotesCommandParser.message(for: outcome) {
        case .succeeded(let message):
          statusMessage = message
          statusIsError = false
          loadReview(clearBanner: false)
        case .error(let message):
          statusMessage = message
          statusIsError = true
        }
      }
    }
  }
}
