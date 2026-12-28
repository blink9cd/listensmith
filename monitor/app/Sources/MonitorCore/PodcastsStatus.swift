import Foundation
import enum MenubarKitCore.Cause

/// Raw error envelope emitted by `listensmith podcasts status --json` when `status.json`
/// is missing or unreadable.
private struct PodcastsErrorPayload: Decodable {
  let statusFilePresent: Bool
  let error: String

  enum CodingKeys: String, CodingKey {
    case statusFilePresent = "status_file_present"
    case error
  }
}

/// Raw snapshot emitted by `listensmith podcasts status --json` when `status.json` is valid.
private struct PodcastsSnapshotPayload: Decodable {
  let running: Bool
  let accessState: String
  let dbFound: Bool
  let queueDepth: Int
  let refusedCount: Int
  let skippedRows: Int
  let lastError: String?

  enum CodingKeys: String, CodingKey {
    case running
    case accessState = "access_state"
    case dbFound = "db_found"
    case queueDepth = "queue_depth"
    case refusedCount = "refused_count"
    case skippedRows = "skipped_rows"
    case lastError = "last_error"
  }
}

/// Translates `listensmith podcasts status --json` output into a standard `HealthReport` so
/// Podcasts health rows, problems, remediation controls, and acknowledgments flow through
/// MonitorCore uniformly.
///
/// Cause strings match Python `mon_podcasts.py` 1-for-1 so CLI and app acknowledgments agree.
public enum PodcastsStatusAdapter {
  /// Stable cause string surfaced when macOS Full Disk Access is denied.
  public static let fullDiskAccessDeniedCause = "Podcasts Full Disk Access is denied"
  /// Stable cause string surfaced when Apple Podcasts' local database is not found.
  public static let databaseMissingCause = "Apple Podcasts database not found"

  /// Decode `output` from `listensmith podcasts status --json` with process `exitCode` into
  /// a `HealthReport`, or return `nil` if `output` is not a Podcasts status payload.
  public static func decode(_ output: Data, exitCode: Int) -> HealthReport? {
    if let errPayload = try? JSONDecoder().decode(PodcastsErrorPayload.self, from: output) {
      return decodeError(errPayload, exitCode: exitCode)
    }
    guard exitCode == 0 || exitCode == 1,
      let snapshot = try? JSONDecoder().decode(PodcastsSnapshotPayload.self, from: output)
    else { return nil }
    return buildReport(snapshot, exitCode: exitCode)
  }

  private static func decodeError(
    _ payload: PodcastsErrorPayload, exitCode: Int
  ) -> HealthReport? {
    if !payload.statusFilePresent && exitCode == 2 {
      let reason = StatusReason(
        kind: StatusReason.cannotJudge,
        text: "status file not found",
        cause: "status file not found")
      return HealthReport(
        tool: Tool.podcasts.rawValue,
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
        tool: Tool.podcasts.rawValue,
        exitCode: 1,
        verdict: StatusReason.needsAttention,
        summary: "status file unreadable",
        rows: [StatusRow(label: "status file", value: "unreadable")],
        reasons: [reason])
    }
    return nil
  }

  private static func buildRows(_ snapshot: PodcastsSnapshotPayload) -> [StatusRow] {
    var rows = [
      StatusRow(label: "running", value: snapshot.running ? "yes" : "no"),
      StatusRow(label: "access", value: snapshot.accessState),
      StatusRow(label: "database", value: snapshot.dbFound ? "found" : "not found"),
      StatusRow(label: "queue", value: "\(snapshot.queueDepth)"),
      StatusRow(label: "refused", value: "\(snapshot.refusedCount)"),
      StatusRow(label: "skipped rows", value: "\(snapshot.skippedRows)"),
    ]
    if let rawError = snapshot.lastError {
      let trimmed = rawError.trimmingCharacters(in: .whitespacesAndNewlines)
      if !trimmed.isEmpty {
        rows.append(StatusRow(label: "last error", value: trimmed))
      }
    }
    return rows
  }

  private static func buildReasons(_ snapshot: PodcastsSnapshotPayload) -> [StatusReason] {
    var reasons: [StatusReason] = []
    if !snapshot.running {
      reasons.append(
        StatusReason(
          kind: StatusReason.needsAttention,
          text: "Podcasts adapter is not running",
          cause: "not running"))
    }
    if snapshot.accessState == "denied" {
      reasons.append(
        StatusReason(
          kind: StatusReason.needsAttention,
          text: fullDiskAccessDeniedCause,
          cause: fullDiskAccessDeniedCause))
    } else if snapshot.accessState == "missing" || !snapshot.dbFound {
      reasons.append(
        StatusReason(
          kind: StatusReason.needsAttention,
          text: databaseMissingCause,
          cause: databaseMissingCause))
    }
    if snapshot.refusedCount > 0 {
      reasons.append(
        StatusReason(
          kind: StatusReason.needsAttention,
          text: "\(snapshot.refusedCount) refused play(s)",
          cause: "refused plays"))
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
    _ snapshot: PodcastsSnapshotPayload, exitCode: Int
  ) -> HealthReport {
    let rows = buildRows(snapshot)
    let reasons = buildReasons(snapshot)
    if let firstReason = reasons.first {
      return HealthReport(
        tool: Tool.podcasts.rawValue,
        exitCode: 1,
        verdict: StatusReason.needsAttention,
        summary: firstReason.text,
        rows: rows,
        reasons: reasons)
    }
    if exitCode == 0 {
      return HealthReport(
        tool: Tool.podcasts.rawValue,
        exitCode: 0,
        verdict: "healthy",
        summary: "healthy",
        rows: rows,
        reasons: [])
    }
    let fallback = StatusReason(
      kind: StatusReason.needsAttention,
      text: "Podcasts adapter reported unhealthy",
      cause: "unhealthy")
    return HealthReport(
      tool: Tool.podcasts.rawValue,
      exitCode: 1,
      verdict: StatusReason.needsAttention,
      summary: "unhealthy",
      rows: rows,
      reasons: [fallback])
  }
}
