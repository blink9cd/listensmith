// Manual override tab for the Liner Notes Review & Override window.
//
// Excluded from coverage as a real-host seam: SwiftUI/AppKit form and file picker.
import AppKit
import MonitorCore
import SwiftUI

/// Manual override target kind for the Manual Override tab.
enum ManualOverrideTarget: String, CaseIterable, Identifiable {
  case artist = "Artist"
  case album = "Album"
  case song = "Song"
  case cover = "Cover"

  var id: String { rawValue }
}

/// Manual override form for artists, albums, songs, and covers.
struct ManualOverrideTab: View {
  /// Matches `ln_overrides.SUMMARY_MAX_BYTES`.
  private static let summaryMaxBytes = 65_536

  let busy: Bool
  let onSubmit: (LinernotesOverrideAction, URL?) -> Void
  let onError: (String) -> Void

  @State private var target: ManualOverrideTarget = .artist
  @State private var artistName = ""
  @State private var albumName = ""
  @State private var songTitle = ""
  @State private var coverKey = ""
  @State private var mbid = ""
  @State private var summaryText = ""
  @State private var imagePath = ""
  @State private var photoCredit = ""

  var body: some View {
    Form {
      Picker("Target", selection: $target) {
        ForEach(ManualOverrideTarget.allCases) { kind in Text(kind.rawValue).tag(kind) }
      }
      .pickerStyle(.segmented)

      if target == .cover {
        TextField("Cover Key", text: $coverKey, prompt: Text("catalog-12345 or album-0123..."))
        filePickerRow(label: "Cover Image", path: $imagePath)
        Button("Save Cover Override") {
          onSubmit(.coverImage(coverKey: coverKey, filePath: imagePath), nil)
        }
        .buttonStyle(.borderedProminent)
        .disabled(busy)
      } else {
        TextField("Artist", text: $artistName)
        if target == .album || target == .song {
          TextField(target == .song ? "Album (optional)" : "Album", text: $albumName)
        }
        if target == .song {
          TextField("Song Title", text: $songTitle)
        }
        HStack {
          TextField("MusicBrainz ID (UUID)", text: $mbid)
          Button("Save MBID") { saveManualMBID() }.disabled(busy)
          Button("Mark No Match") { saveManualNoMatch() }.disabled(busy)
        }
        VStack(alignment: .leading, spacing: 4) {
          Text("Custom Summary").font(.caption).foregroundStyle(.secondary)
          TextEditor(text: $summaryText).frame(height: 80).border(Color.secondary.opacity(0.3))
          Button("Save Summary") { saveManualSummary() }.disabled(busy)
        }
        if target == .artist {
          filePickerRow(label: "Artist Photo", path: $imagePath)
          TextField("Photo Credit (optional)", text: $photoCredit)
          Button("Save Photo") {
            onSubmit(
              .artistPhoto(artist: artistName, filePath: imagePath, credit: photoCredit), nil)
          }
          .disabled(busy)
        }
      }
    }
    .formStyle(.grouped)
  }

  private func filePickerRow(label: String, path: Binding<String>) -> some View {
    HStack {
      TextField(label, text: path)
      Button("Browse…") {
        if let picked = chooseLocalFile() { path.wrappedValue = picked }
      }
    }
  }

  private func saveManualMBID() {
    switch target {
    case .artist: onSubmit(.artistMBID(artist: artistName, mbid: mbid), nil)
    case .album: onSubmit(.albumMBID(artist: artistName, album: albumName, mbid: mbid), nil)
    case .song:
      onSubmit(.songMBID(artist: artistName, title: songTitle, album: albumName, mbid: mbid), nil)
    case .cover: break
    }
  }

  private func saveManualNoMatch() {
    switch target {
    case .artist: onSubmit(.artistNoMatch(artist: artistName), nil)
    case .album: onSubmit(.albumNoMatch(artist: artistName, album: albumName), nil)
    case .song: onSubmit(.songNoMatch(artist: artistName, title: songTitle, album: albumName), nil)
    case .cover: break
    }
  }

  private func saveManualSummary() {
    guard target != .cover else {
      onError("Covers do not support summary overrides.")
      return
    }
    let trimmed = summaryText.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else {
      onError("Summary cannot be empty.")
      return
    }
    let data = Data(trimmed.utf8)
    guard data.count <= Self.summaryMaxBytes else {
      onError("Summary exceeds maximum size of \(Self.summaryMaxBytes) bytes.")
      return
    }
    let staged = SettingsFileStore.writePrivateTempFile(
      in: FileManager.default.temporaryDirectory,
      name: "listensmith-summary-\(UUID().uuidString).txt",
      data: data)
    guard case .success(let temp) = staged else {
      if case .failure(let error) = staged {
        onError("Could not stage summary file: \(error.description)")
      }
      return
    }
    let action: LinernotesOverrideAction =
      switch target {
      case .artist: .artistSummaryFile(artist: artistName, filePath: temp.path)
      case .album: .albumSummaryFile(artist: artistName, album: albumName, filePath: temp.path)
      case .song:
        .songSummaryFile(
          artist: artistName, title: songTitle, album: albumName, filePath: temp.path)
      case .cover: .artistSummaryFile(artist: artistName, filePath: temp.path)
      }
    onSubmit(action, temp)
  }
}

/// Present a native single-file chooser dialog.
@MainActor
func chooseLocalFile() -> String? {
  let panel = NSOpenPanel()
  panel.canChooseFiles = true
  panel.canChooseDirectories = false
  panel.allowsMultipleSelection = false
  return panel.runModal() == .OK ? panel.url?.path : nil
}
