"""Text (Markdown) and JSON renderers for `listensmith recap`.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import json
from dataclasses import asdict

from rc_stats import RecapReport


def format_duration(seconds: int) -> str:
    """Format `seconds` as `Xh Ym` or `Ym`."""
    minutes = round(seconds / 60)
    hours, rem = divmod(minutes, 60)
    if hours > 0:
        return f"{hours}h {rem}m"
    return f"{rem}m"


def render_json(report: RecapReport) -> str:
    """Serialize `report` as pretty-printed UTF-8 JSON."""
    return json.dumps(asdict(report), indent=2, ensure_ascii=False) + "\n"


def render_text(report: RecapReport) -> str:
    """Render `report` as a readable Markdown terminal summary."""
    busiest = (
        f"; busiest: {report.busiest_day[0]} with {report.busiest_day[1]}"
        if report.busiest_day is not None
        else ""
    )
    lines: list[str] = [
        f"# Listensmith Recap — {report.period}",
        "",
        f"- **Total listens:** {report.total_listens} ({format_duration(report.total_seconds)})",
        f"- **Variety:** {report.distinct_artists} artists · {report.distinct_albums} albums · {report.distinct_tracks} tracks",
        f"- **Active days:** {report.active_days} (longest streak: {report.longest_streak_days} days{busiest})",
        f"- **Listening Persona:** {report.persona.name} — {report.persona.reason}",
    ]
    if report.intro_track is not None:
        lines.append(
            f"- **Intro track:** {report.intro_track.track} — {report.intro_track.artist} ({report.intro_track.date})"
        )
    if report.closing_track is not None:
        lines.append(
            f"- **Closing track:** {report.closing_track.track} — {report.closing_track.artist} ({report.closing_track.date})"
        )
    if report.returning_artists > 0:
        lines.append(
            f"- **Discoveries:** {report.new_artists} new artists · {report.returning_artists} returning"
        )
    if report.sources:
        lines.extend(["", "## Sources", ""])
        for src in report.sources:
            lines.append(
                f"- **{src.label}:** {src.listens} plays ({format_duration(src.seconds)})"
            )
    if report.devices:
        lines.extend(["", "## Devices", ""])
        for dev in report.devices:
            lines.append(
                f"- **{dev.label}:** {dev.listens} plays ({format_duration(dev.seconds)})"
            )
    lines.extend(["", f"## Top Artists (by {report.rank_by})", ""])
    for idx, card in enumerate(report.top_artists, 1):
        lines.append(
            f"{idx}. **{card.artist}** — {card.listens} plays ({format_duration(card.seconds)}, "
            f"{card.distinct_days} days, top track: {card.top_track})"
        )
    if report.top_albums:
        lines.extend(["", f"## Top Albums (by {report.rank_by})", ""])
        for idx, alb in enumerate(report.top_albums, 1):
            lines.append(
                f"{idx}. **{alb.album}** — {alb.artist} ({alb.listens} plays, "
                f"{format_duration(alb.seconds)}, {alb.distinct_tracks} tracks)"
            )
    lines.extend(["", f"## Top Tracks (by {report.rank_by})", ""])
    for idx, trk in enumerate(report.top_tracks, 1):
        lines.append(
            f"{idx}. **{trk.track}** — {trk.artist} ({trk.listens} plays, {format_duration(trk.seconds)})"
        )
    lines.extend(["", "## Monthly Movement", ""])
    for era in report.monthly:
        lines.append(
            f"- **{era.month}:** {era.listens} plays ({format_duration(era.seconds)}) — "
            f"#1 artist: {era.top_artist} · #1 track: {era.top_track}"
        )
    if report.yearly_history:
        lines.extend(["", "## Time Machine", ""])
        for yr in report.yearly_history:
            lines.append(
                f"- **{yr.year}:** {yr.listens} plays ({format_duration(yr.seconds)}) — top artist: {yr.top_artist}"
            )
    return "\n".join(lines) + "\n"
