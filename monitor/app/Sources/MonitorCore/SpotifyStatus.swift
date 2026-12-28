import Foundation
import enum MenubarKitCore.Cause

/// Raw error envelope emitted by `listensmith spotify status --json` when `status.json`
/// is missing or unreadable.
private struct SpotifyErrorPayload: Decodable {
  let statusFilePresent: Bool
  let error: String

  enum CodingKeys: String, CodingKey {
    case statusFilePresent = "status_file_present"
    case error
  }
}

/// Raw snapshot emitted by `listensmith spotify status --json` when `status.json` is valid.
private struct SpotifySnapshotPayload: Decodable {
  let running: Bool
  let automationState: String
  let spotifyRunning: Bool
  let queueDepth: Int
  let refusedCount: Int
  let droppedNotices: Int
  let lastError: String?

  enum CodingKeys: String, CodingKey {
    case running
    case automationState = "automation_state"
    case spotifyRunning = "spotify_running"
    case queueDepth = "queue_depth"
    case refusedCount = "refused_count"
    case droppedNotices = "dropped_notices"
    case lastError = "last_error"
  }
}

/// Translates `listensmith spotify status --json` output into a standard `HealthReport` so
/// Spotify health rows, problems, and acknowledgments flow through MonitorCore uniformly.
///
/// Cause strings match Python `mon_spotify.py` 1-for-1 so CLI and app acknowledgments agree.
public enum SpotifyStatusAdapter {
  /// Decode `output` from `listensmith spotify status --json` with process `exitCode` into
  /// a `HealthReport`, or return `nil` if `output` is not a Spotify status payload.
  public static func decode(_ output: Data, exitCode: Int) -> HealthReport? {
    if let errPayload = try? JSONDecoder().decode(SpotifyErrorPayload.self, from: output) {
      return decodeError(errPayload, exitCode: exitCode)
    }
    guard exitCode == 0 || exitCode == 1,
      let snapshot = try? JSONDecoder().decode(SpotifySnapshotPayload.self, from: output)
    else { return nil }
    return buildReport(snapshot, exitCode: exitCode)
  }

  private static func decodeError(
    _ payload: SpotifyErrorPayload, exitCode: Int
  ) -> HealthReport? {
    if !payload.statusFilePresent && exitCode == 2 {
      let reason = StatusReason(
        kind: StatusReason.cannotJudge,
        text: "status file not found",
        cause: "status file not found")
      return HealthReport(
        tool: Tool.spotify.rawValue,
        exitCode: 2,
        verdict: StatusReason.cannotJudge,
        summary: "not running (status file not found)",
        rows: [StatusRow(label: "status file", value: "missing")],
        reasons: [reason])
    }
    if payload.statusFilePresent && exitCode == 1 {
      let reason = StatusReason(
        kind: StatusReason.needsAttention,
        text: "status file unreadable: \(payload.error)",
        cause: "status file unreadable")
      return HealthReport(
        tool: Tool.spotify.rawValue,
        exitCode: 1,
        verdict: StatusReason.needsAttention,
        summary: "status file unreadable",
        rows: [StatusRow(label: "status file", value: "unreadable")],
        reasons: [reason])
    }
    return nil
  }

  private static func buildRows(_ snapshot: SpotifySnapshotPayload) -> [StatusRow] {
    var rows = [
      StatusRow(label: "running", value: snapshot.running ? "yes" : "no"),
      StatusRow(label: "automation", value: snapshot.automationState),
      StatusRow(label: "spotify", value: snapshot.spotifyRunning ? "running" : "not running"),
      StatusRow(label: "queue", value: "\(snapshot.queueDepth)"),
      StatusRow(label: "refused", value: "\(snapshot.refusedCount)"),
      StatusRow(label: "dropped notices", value: "\(snapshot.droppedNotices)"),
    ]
    if let rawError = snapshot.lastError {
      let trimmed = rawError.trimmingCharacters(in: .whitespacesAndNewlines)
      if !trimmed.isEmpty {
        rows.append(StatusRow(label: "last error", value: trimmed))
      }
    }
    return rows
  }

  private static func buildReasons(_ snapshot: SpotifySnapshotPayload) -> [StatusReason] {
    var reasons: [StatusReason] = []
    if !snapshot.running {
      reasons.append(
        StatusReason(
          kind: StatusReason.needsAttention,
          text: "Spotify adapter is not running",
          cause: "not running"))
    }
    if snapshot.automationState == "denied" {
      reasons.append(
        StatusReason(
          kind: StatusReason.needsAttention,
          text: "Spotify Automation permission is denied",
          cause: "automation permission denied"))
    }
    if snapshot.refusedCount > 0 {
      reasons.append(
        StatusReason(
          kind: StatusReason.needsAttention,
          text: "\(snapshot.refusedCount) refused play(s)",
          cause: "refused plays"))
    }
    if snapshot.droppedNotices > 0 {
      reasons.append(
        StatusReason(
          kind: StatusReason.needsAttention,
          text: "\(snapshot.droppedNotices) dropped playback notice(s)",
          cause: "dropped playback notices"))
    }
    if let rawError = snapshot.lastError {
      let trimmed = rawError.trimmingCharacters(in: .whitespacesAndNewlines)
      if !trimmed.isEmpty {
        let text = "last error: \(trimmed)"
        reasons.append(
          StatusReason(
            kind: StatusReason.needsAttention,
            text: text,
            cause: Cause.steady(text)))
      }
    }
    return reasons
  }

  private static func buildReport(
    _ snapshot: SpotifySnapshotPayload, exitCode: Int
  ) -> HealthReport {
    let rows = buildRows(snapshot)
    let reasons = buildReasons(snapshot)
    if let firstReason = reasons.first {
      return HealthReport(
        tool: Tool.spotify.rawValue,
        exitCode: 1,
        verdict: StatusReason.needsAttention,
        summary: firstReason.text,
        rows: rows,
        reasons: reasons)
    }
    if exitCode == 0 {
      return HealthReport(
        tool: Tool.spotify.rawValue,
        exitCode: 0,
        verdict: "healthy",
        summary: "healthy",
        rows: rows,
        reasons: [])
    }
    let fallback = StatusReason(
      kind: StatusReason.needsAttention,
      text: "Spotify adapter reported unhealthy",
      cause: "unhealthy")
    return HealthReport(
      tool: Tool.spotify.rawValue,
      exitCode: 1,
      verdict: StatusReason.needsAttention,
      summary: "unhealthy",
      rows: rows,
      reasons: [fallback])
  }
}
