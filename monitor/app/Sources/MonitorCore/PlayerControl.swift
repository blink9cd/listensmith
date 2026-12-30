import Foundation
import protocol MenubarKitCore.Cancellable

/// Pure seek-position helpers shared between the progress bar and `PlayerCommand.seek`.
public enum PlayerControl {
  /// Convert a horizontal `fraction` (`0...1`) across a track of `duration` seconds into a
  /// clamped seek position in `0...duration`, or `nil` when `duration` or `fraction` is
  /// non-finite or `duration <= 0`.
  public static func seekPosition(fraction: Double, duration: Double) -> Double? {
    guard duration.isFinite, duration > 0, fraction.isFinite else { return nil }
    return min(max(fraction, 0), 1) * duration
  }
}

/// One playback command sent from the Monitor tray to the relay (`POST /1/player-control`).
public enum PlayerCommand: Equatable, Sendable {
  /// Jump to the previous track.
  case previous
  /// Toggle play or pause.
  case playPause
  /// Advance to the next track.
  case next
  /// Seek to `seconds` into the current track.
  case seek(Double)

  /// JSON wire payload accepted by `rl_control.parse_request`.
  public func encodedBody() -> Data {
    let payload: String
    switch self {
    case .previous:
      payload = #"{"action":"previous"}"#
    case .playPause:
      payload = #"{"action":"playpause"}"#
    case .next:
      payload = #"{"action":"next"}"#
    case .seek(let seconds):
      let clamped = seconds.isFinite ? max(0, seconds) : 0
      payload = String(format: #"{"action":"seek","position_seconds":%.3f}"#, clamped)
    }
    return Data(payload.utf8)
  }
}

/// Posts player-control commands to the relay's loopback `/1/player-control` route using the
/// store token read fresh on every call.
@MainActor
public final class PlayerController {
  /// Maximum answer body read back from the relay.
  static let maxAnswerBytes = 1024
  /// Request timeout in seconds; strictly above relay's 5.5 s `RUNNER_WAIT_TIMEOUT_S`.
  static let timeoutSeconds: TimeInterval = 6

  /// Optimistic playing state while a play/pause request is in flight, else nil.
  public private(set) var pendingPlaying: Bool?
  private let url: URL?
  private let poster: any HTTPPoster
  private let tokens: any TokenReader
  private var nextID = 0
  private var playPauseGen = 0
  private var lastLivePlaying: Bool?
  private var stateRev = 0
  private var handles: [Int: any Cancellable] = [:]

  /// Build a controller targeting `settings.playerControlURL`.
  public init(
    settings: MonitorSettings, poster: any HTTPPoster, tokens: any TokenReader
  ) {
    self.url = settings.playerControlURL
    self.poster = poster
    self.tokens = tokens
  }

  /// Send `command` to the relay; no-ops cleanly when the relay URL lacks a port or the
  /// store token cannot be read.
  public func send(_ command: PlayerCommand, done: (@MainActor (Bool) -> Void)? = nil) {
    postCommand(command) { succeeded, _ in done?(succeeded) }
  }

  /// Optimistically flip play/pause, notify `onChange`, and reconcile from the HTTP reply.
  public func togglePlayPause(
    currentlyPlaying: Bool, onChange: @escaping @MainActor () -> Void
  ) {
    let base = pendingPlaying ?? currentlyPlaying
    pendingPlaying = !base
    playPauseGen += 1
    let gen = playPauseGen
    let sendRev = stateRev
    onChange()
    postCommand(.playPause) { [weak self] succeeded, state in
      guard let self, self.playPauseGen == gen else { return }
      if self.stateRev != sendRev {
        self.pendingPlaying = nil
      } else if succeeded, let state, state == "playing" || state == "paused" {
        let repliedPlaying = (state == "playing")
        self.pendingPlaying = (self.lastLivePlaying == repliedPlaying) ? nil : repliedPlaying
      } else {
        self.pendingPlaying = nil
      }
      onChange()
    }
  }

  /// Clear `pendingPlaying` once an authoritative SSE frame matches it (or when no view exists).
  public func reconcilePendingPlaying(livePlaying: Bool?) {
    if livePlaying != lastLivePlaying || (livePlaying == nil && pendingPlaying != nil) {
      lastLivePlaying = livePlaying
      stateRev += 1
    }
    if livePlaying == nil || pendingPlaying == livePlaying {
      pendingPlaying = nil
    }
  }

  /// Cancel every in-flight player-control request.
  public func stop() {
    playPauseGen += 1
    pendingPlaying = nil
    lastLivePlaying = nil
    stateRev += 1
    for handle in handles.values { handle.cancel() }
    handles.removeAll()
  }

  private struct ControlReply: Decodable {
    let state: String?
  }

  private func postCommand(
    _ command: PlayerCommand, done: (@MainActor (Bool, String?) -> Void)? = nil
  ) {
    guard let url, case .token(let token) = tokens.readToken() else {
      done?(false, nil)
      return
    }
    let request = PostRequest(
      url: url,
      headers: [
        "Authorization": "Token \(token)",
        "Content-Type": "application/json",
      ],
      body: command.encodedBody(),
      timeoutSeconds: Self.timeoutSeconds,
      maxBytes: Self.maxAnswerBytes)
    nextID += 1
    let id = nextID
    handles[id] = poster.post(request) { [weak self] outcome in
      self?.finish(id: id, outcome: outcome, done: done)
    }
  }

  private func finish(
    id: Int, outcome: FetchOutcome, done: (@MainActor (Bool, String?) -> Void)?
  ) {
    handles.removeValue(forKey: id)
    if case .fetched(let data) = outcome {
      let reply = try? JSONDecoder().decode(ControlReply.self, from: data)
      done?(true, reply?.state)
    } else {
      done?(false, nil)
    }
  }
}
