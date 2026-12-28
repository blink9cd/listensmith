// The top SONG section of the menu: album cover, track metadata, seekable progress bar,
// and compact playback controls.
//
// Excluded from coverage as a real-host SwiftUI view over MonitorCore's `NowPlayingLine`.
import MonitorCore
import SwiftUI

/// The top section's track: a cover, the track's lines, and the progress bar. The line in
/// its place is the section's empty message, which the kit's `MenuSection` draws.
struct NowPlayingView: View {
  /// The cover's side, in points.
  static let coverSide: CGFloat = 64

  let line: NowPlayingLine
  let playing: Bool
  let state: AppState

  var body: some View {
    if case .track(let track) = line {
      HStack(alignment: .top, spacing: 12) {
        // Through its own ephemeral session, never the shared one's disk cache.
        CoverImage(url: track.coverURL, side: Self.coverSide)
        TrackText(track: track, playing: playing, state: state)
      }
      // The same inset as the kit's `MessageLine`, which stands in this place.
      .padding(.horizontal, 10).padding(.vertical, 4)
    }
  }
}

/// The track's title, artist, album, progress, and compact playback controls.
private struct TrackText: View {
  let track: TrackLine
  let playing: Bool
  let state: AppState

  var body: some View {
    VStack(alignment: .leading, spacing: 2) {
      HStack(spacing: 4) {
        Text(track.title).fontWeight(.semibold).lineLimit(1)
        if track.favorited { Image(systemName: "heart.fill").foregroundStyle(.red) }
      }
      Text(track.artist).foregroundStyle(.secondary).lineLimit(1)
      Text(track.albumLine).foregroundStyle(.secondary).lineLimit(1)
      if let progress = track.progress {
        SeekableProgressBar(progress: progress, durationSeconds: track.durationSeconds) {
          state.controller.sendPlayerCommand(.seek($0))
        }
      }
      HStack {
        Text(track.elapsedText)
        Spacer()
        Text(track.durationText ?? "")
      }
      .font(.caption2.monospacedDigit()).foregroundStyle(.secondary)
      HStack(spacing: 12) {
        Button {
          state.controller.sendPlayerCommand(.previous)
        } label: {
          Image(systemName: "backward.fill")
        }
        .accessibilityLabel("Previous track")
        let shownPlaying = state.controller.pendingPlaying ?? playing
        Button {
          state.controller.sendPlayerCommand(.playPause)
        } label: {
          Image(systemName: shownPlaying ? "pause.fill" : "play.fill")
        }
        .accessibilityLabel(shownPlaying ? "Pause" : "Play")
        Button {
          state.controller.sendPlayerCommand(.next)
        } label: {
          Image(systemName: "forward.fill")
        }
        .accessibilityLabel("Next track")
      }
      .buttonStyle(.borderless)
      .controlSize(.small)
      .padding(.top, 2)
    }
  }
}
