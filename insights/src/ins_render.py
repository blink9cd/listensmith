"""Markdown text and JSON renderers for `listensmith insights` reports.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import json

import ins_cleanup
import ins_discover


def _json_dumps(data: dict[str, object]) -> str:
    """Serialize `data` as pretty UTF-8 JSON with a trailing newline."""
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def cleanup_to_dict(
    report: ins_cleanup.CleanupReport,
    applied: ins_cleanup.ApplyResult | None = None,
) -> dict[str, object]:
    """Convert a `CleanupReport` (and optional `ApplyResult`) to a JSON-ready dict."""
    payload: dict[str, object] = {
        "total_plays": report.total_plays,
        "suggestion_count": len(report.suggestions),
        "counts_by_rule": dict(report.counts_by_rule),
        "suggestions": [
            {
                "rule": item.rule,
                "kind": item.kind,
                "submission_client": item.submission_client,
                "play_id": item.play_id,
                "listened_at": item.listened_at,
                "artist": item.artist,
                "track": item.track,
                "album": item.album,
                "amend": dict(item.amend) if item.amend is not None else None,
                "reason": item.reason,
            }
            for item in report.suggestions
        ],
    }
    if applied is not None:
        payload["applied"] = {
            "count": applied.applied,
            "ids": list(applied.applied_ids),
            "failed": list(applied.failed),
        }
    return payload


def render_cleanup(
    report: ins_cleanup.CleanupReport,
    *,
    output_format: str = "text",
    applied: ins_cleanup.ApplyResult | None = None,
) -> str:
    """Render a cleanup report in `text` (Markdown) or `json`."""
    if output_format == "json":
        return _json_dumps(cleanup_to_dict(report, applied))
    lines = [
        "# Listensmith Cleanup Suggestions",
        "",
        f"- **Plays scanned:** {report.total_plays}",
        f"- **Suggestions:** {len(report.suggestions)}",
    ]
    if report.counts_by_rule:
        parts = [f"{k}={v}" for k, v in sorted(report.counts_by_rule.items())]
        lines.append(f"- **By rule:** {', '.join(parts)}")
    if applied is not None:
        lines.append(f"- **Applied corrections:** {applied.applied}")
        for err in applied.failed:
            lines.append(f"  - failed: {err}")
    if report.suggestions:
        lines.append("")
        for idx, item in enumerate(report.suggestions, start=1):
            action = (
                f"amend {dict(item.amend)}"
                if item.kind == "amend" and item.amend is not None
                else "ignore"
            )
            lines.append(
                f"{idx}. `[{item.rule}]` {item.artist} — {item.track} "
                f"({item.submission_client}): {action} ({item.reason})"
            )
    return "\n".join(lines) + "\n"


def render_on_this_day(
    report: ins_discover.OnThisDayReport, *, output_format: str = "text"
) -> str:
    """Render an On This Day report in `text` (Markdown) or `json`."""
    if output_format == "json":
        return _json_dumps(report.to_dict())
    lines = [f"# On This Day — {report.month:02d}-{report.day:02d}", ""]
    if not report.years:
        lines.append("No plays recorded on this date.")
        return "\n".join(lines) + "\n"
    for yr in report.years:
        lines.append(f"## {yr.year} ({yr.total_plays} plays)")
        if yr.top_artists:
            artists = ", ".join(f"{a.name} ({a.plays})" for a in yr.top_artists)
            lines.append(f"- **Top artists:** {artists}")
        if yr.top_tracks:
            tracks = ", ".join(
                f"{t.track} — {t.artist} ({t.plays})" for t in yr.top_tracks
            )
            lines.append(f"- **Top tracks:** {tracks}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_forgotten(
    report: ins_discover.ForgottenReport, *, output_format: str = "text"
) -> str:
    """Render a Forgotten Favorites report in `text` (Markdown) or `json`."""
    if output_format == "json":
        return _json_dumps(report.to_dict())
    lines = [
        "# Forgotten Favorites",
        "",
        f"- **Reference date:** {report.reference_date.isoformat()}",
        f"- **Threshold:** >= {report.min_plays} plays, quiet >= {report.quiet_days} days",
        "",
    ]
    if not report.artists and not report.albums:
        lines.append("No forgotten favorites matched the current thresholds.")
        return "\n".join(lines) + "\n"
    if report.artists:
        lines.append("## Artists")
        for idx, art in enumerate(report.artists, start=1):
            lines.append(
                f"{idx}. **{art.artist}** — {art.lifetime_plays} plays "
                f"(last played {art.last_played_date.isoformat()}, {art.days_since}d ago)"
            )
        lines.append("")
    if report.albums:
        lines.append("## Albums")
        for idx, alb in enumerate(report.albums, start=1):
            lines.append(
                f"{idx}. **{alb.album}** — {alb.artist} — {alb.lifetime_plays} plays "
                f"(last played {alb.last_played_date.isoformat()}, {alb.days_since}d ago)"
            )
    return "\n".join(lines).rstrip() + "\n"


def render_albums(
    report: ins_discover.AlbumSessionsReport, *, output_format: str = "text"
) -> str:
    """Render an Album Sessions report in `text` (Markdown) or `json`."""
    if output_format == "json":
        return _json_dumps(report.to_dict())
    pct = round(report.session_share * 100.0, 1)
    lines = [
        "# Album Listener vs. Track Hopper",
        "",
        f"- **Style:** {report.style_label}",
        f"- **Album-session share:** {pct}% ({report.session_plays} of {report.total_counted_plays} plays)",
        f"- **Full-album sessions:** {report.session_count}",
    ]
    if report.top_albums:
        lines.append("")
        lines.append("## Top Full-Album Listens")
        for idx, item in enumerate(report.top_albums, start=1):
            lines.append(
                f"{idx}. **{item.album}** — {item.artist}: "
                f"{item.sessions} session(s), {item.total_plays} plays"
            )
    return "\n".join(lines) + "\n"


def render_skips(
    report: ins_discover.SkipReport, *, output_format: str = "text"
) -> str:
    """Render a Skip Rate report in `text` (Markdown) or `json`."""
    if output_format == "json":
        return _json_dumps(report.to_dict())
    pct = round(report.overall_skip_rate * 100.0, 1)
    lines = [
        "# Skip Rate Analytics",
        "",
        f"- **Measured plays:** {report.measured_plays}",
        f"- **Skipped plays:** {report.skipped_plays} ({pct}%)",
        f"- **Average time before skip:** {report.avg_skip_seconds:.1f}s",
    ]
    if report.top_skipped_tracks:
        lines.append("")
        lines.append("## Most Skipped Tracks")
        for idx, tr in enumerate(report.top_skipped_tracks, start=1):
            rate = round(tr.skip_rate * 100.0, 1)
            lines.append(
                f"{idx}. **{tr.track}** — {tr.artist}: "
                f"{tr.skips}/{tr.attempts} skipped ({rate}%, avg {tr.avg_skip_seconds:.1f}s)"
            )
    if report.top_skipped_artists:
        lines.append("")
        lines.append("## Most Skipped Artists")
        for idx, art in enumerate(report.top_skipped_artists, start=1):
            rate = round(art.skip_rate * 100.0, 1)
            lines.append(
                f"{idx}. **{art.artist}**: "
                f"{art.skips}/{art.attempts} skipped ({rate}%, avg {art.avg_skip_seconds:.1f}s)"
            )
    return "\n".join(lines) + "\n"
