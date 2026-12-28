"""Offline SVG, Markdown, and HTML visual renderers for `listensmith compare`.

Entry point assumptions: imported only, with `compare/src/` on `sys.path`.
Produces pure offline SVG, HTML, and Markdown with zero network requests
and zero third-party image dependencies.
"""

from __future__ import annotations

import colorsys
import hashlib
import html
import re
from typing import Final

import cmp_types

COLLAGE_WIDTH: Final = 900
COLLAGE_HEADER_HEIGHT: Final = 60
COLLAGE_HEIGHT: Final = 960
COLLAGE_MARGIN: Final = 15
COLLAGE_GAP: Final = 15
VALID_GRIDS: Final = frozenset({3, 5})

RECEIPT_WIDTH: Final = 540
RECEIPT_HEIGHT: Final = 960
MIN_RECEIPT_TOP: Final = 1
MAX_RECEIPT_TOP: Final = 20
BARCODE_BAR_COUNT: Final = 42

SVG_NS: Final = "http://www.w3.org/2000/svg"
FONT_SANS: Final = (
    "system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
)
FONT_MONO: Final = "'SFMono-Regular', ui-monospace, Menlo, Consolas, monospace"


_XML_ILLEGAL_RE: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _escape(text: str) -> str:
    """Strip XML 1.0 illegal control characters and escape text for SVG or HTML."""
    return html.escape(_XML_ILLEGAL_RE.sub("", text), quote=True)


def _truncate(text: str, max_chars: int) -> str:
    """Truncate text to at most `max_chars` characters, appending an ellipsis."""
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "\u2026"


def _format_plays(plays: int) -> str:
    """Format a play count with thousands separators and singular/plural unit."""
    unit = "play" if plays == 1 else "plays"
    return f"{plays:,} {unit}"


def _hls_hex(hue_deg: int, lightness: float, saturation: float) -> str:
    """Convert HLS (hue in degrees, L/S in [0, 1]) to a `#rrggbb` hex color."""
    r, g, b = colorsys.hls_to_rgb(hue_deg / 360.0, lightness, saturation)
    return f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"


def _album_gradient_colors(artist: str, album: str) -> tuple[str, str]:
    """Derive a deterministic dark-surface gradient pair from an album's SHA-256."""
    digest = hashlib.sha256(f"{artist}\0{album}".encode()).digest()
    hue_start = (digest[0] * 360) // 256
    hue_end = (hue_start + 35 + (digest[1] % 55)) % 360
    saturation = 0.48 + (digest[2] / 255.0) * 0.18
    color_start = _hls_hex(hue_start, 0.24, saturation)
    color_end = _hls_hex(hue_end, 0.12, saturation)
    return color_start, color_end


def _render_collage_tile(
    album: cmp_types.CardAlbum | None,
    *,
    index: int,
    x: int,
    y: int,
    size: int,
    grid: int,
) -> tuple[str | None, str]:
    """Render one album tile (or placeholder) and its optional gradient definition."""
    radius = 12 if grid == 3 else 8
    if album is None:
        cx = x + size // 2
        cy = y + size // 2 + 5
        tile = (
            f'  <g data-slot="{index + 1}">\n'
            f'    <rect x="{x}" y="{y}" width="{size}" height="{size}" '
            f'rx="{radius}" fill="#141826" stroke="#262c40" stroke-width="1"/>\n'
            f'    <text x="{cx}" y="{cy}" text-anchor="middle" '
            f'font-family="{FONT_SANS}" font-size="14" fill="#94a3b8">—</text>\n'
            "  </g>"
        )
        return None, tile

    grad_id = f"tile-grad-{index}"
    clip_id = f"tile-clip-{index}"
    c1, c2 = _album_gradient_colors(album.artist, album.album)
    tile_defs = (
        f'    <linearGradient id="{grad_id}" x1="0%" y1="0%" x2="100%" y2="100%">\n'
        f'      <stop offset="0%" stop-color="{c1}"/>\n'
        f'      <stop offset="100%" stop-color="{c2}"/>\n'
        "    </linearGradient>\n"
        f'    <clipPath id="{clip_id}">\n'
        f'      <rect x="{x}" y="{y}" width="{size}" height="{size}" rx="{radius}"/>\n'
        "    </clipPath>"
    )

    pad = 16 if grid == 3 else 10
    title_size = 18 if grid == 3 else 12
    artist_size = 14 if grid == 3 else 10
    plays_size = 12 if grid == 3 else 9
    max_title = 24 if grid == 3 else 16
    max_artist = 28 if grid == 3 else 18

    album_text = _escape(_truncate(album.album, max_title))
    artist_text = _escape(_truncate(album.artist, max_artist))
    plays_text = _escape(_format_plays(album.plays))

    rank_y = y + pad + plays_size
    plays_y = y + size - pad
    artist_y = plays_y - plays_size - 8
    title_y = artist_y - artist_size - 6

    tile = (
        f'  <g data-slot="{index + 1}">\n'
        f'    <rect x="{x}" y="{y}" width="{size}" height="{size}" '
        f'rx="{radius}" fill="url(#{grad_id})" stroke="#262c40" stroke-width="1"/>\n'
        f'    <g clip-path="url(#{clip_id})">\n'
        f'      <text x="{x + pad}" y="{rank_y}" font-family="{FONT_MONO}" '
        f'font-size="{plays_size}" fill="#fbbf24">#{index + 1:02d}</text>\n'
        f'      <text x="{x + pad}" y="{title_y}" font-family="{FONT_SANS}" '
        f'font-size="{title_size}" font-weight="700" fill="#f8f5ee">'
        f"{album_text}</text>\n"
        f'      <text x="{x + pad}" y="{artist_y}" font-family="{FONT_SANS}" '
        f'font-size="{artist_size}" fill="#94a3b8">{artist_text}</text>\n'
        f'      <text x="{x + pad}" y="{plays_y}" font-family="{FONT_MONO}" '
        f'font-size="{plays_size}" fill="#fbbf24">{plays_text}</text>\n'
        "    </g>\n"
        "  </g>"
    )
    return tile_defs, tile


def render_album_collage_svg(
    card: cmp_types.TasteCard,
    *,
    grid: int = 3,
    title: str | None = None,
) -> str:
    """Render an offline 3x3 or 5x5 album collage as a 900x960 dark-mode SVG."""
    if grid not in VALID_GRIDS:
        raise ValueError(f"grid must be 3 or 5, got {grid}")

    heading = title if title is not None else f"{card.label} — {grid}x{grid} Albums"
    tile_size = (COLLAGE_WIDTH - 2 * COLLAGE_MARGIN - (grid - 1) * COLLAGE_GAP) // grid

    defs: list[str] = []
    tiles: list[str] = []
    total_slots = grid * grid
    for idx in range(total_slots):
        row, col = divmod(idx, grid)
        tx = COLLAGE_MARGIN + col * (tile_size + COLLAGE_GAP)
        ty = COLLAGE_HEADER_HEIGHT + COLLAGE_MARGIN + row * (tile_size + COLLAGE_GAP)
        album = card.albums[idx] if idx < len(card.albums) else None
        grad_def, tile_svg = _render_collage_tile(
            album, index=idx, x=tx, y=ty, size=tile_size, grid=grid
        )
        if grad_def is not None:
            defs.append(grad_def)
        tiles.append(tile_svg)

    defs_block = "\n".join(defs)
    tiles_block = "\n".join(tiles)
    summary = _escape(_format_plays(card.total_plays))
    escaped_heading = _escape(_truncate(heading, 48))

    return (
        f'<svg xmlns="{SVG_NS}" width="{COLLAGE_WIDTH}" height="{COLLAGE_HEIGHT}" '
        f'viewBox="0 0 {COLLAGE_WIDTH} {COLLAGE_HEIGHT}">\n'
        "  <defs>\n"
        '    <linearGradient id="sunset-accent" x1="0%" y1="0%" x2="100%" y2="0%">\n'
        '      <stop offset="0%" stop-color="#fbbf24"/>\n'
        '      <stop offset="100%" stop-color="#fb7185"/>\n'
        "    </linearGradient>\n"
        f"{defs_block}\n"
        "  </defs>\n"
        f'  <rect width="{COLLAGE_WIDTH}" height="{COLLAGE_HEIGHT}" fill="#0b0d14"/>\n'
        f'  <rect x="0" y="0" width="{COLLAGE_WIDTH}" height="4" fill="url(#sunset-accent)"/>\n'
        f'  <text x="{COLLAGE_MARGIN}" y="40" font-family="{FONT_SANS}" '
        f'font-size="22" font-weight="700" fill="#f8f5ee">{escaped_heading}</text>\n'
        f'  <text x="{COLLAGE_WIDTH - COLLAGE_MARGIN}" y="40" text-anchor="end" '
        f'font-family="{FONT_MONO}" font-size="14" fill="#94a3b8">{summary}</text>\n'
        f"{tiles_block}\n"
        "</svg>"
    )


def _receipt_rows(
    card: cmp_types.TasteCard, top: int
) -> tuple[str, list[tuple[str, str, int]]]:
    """Select receipt rows: top tracks, falling back to top artists when empty."""
    if card.tracks:
        return ("TOP TRACKS", [(t.track, t.artist, t.plays) for t in card.tracks[:top]])
    if card.artists:
        return ("TOP ARTISTS", [(a.artist, "", a.plays) for a in card.artists[:top]])
    return ("TOP TRACKS", [])


def _render_barcode_svg(seed: str, *, x: int, y: int, width: int, height: int) -> str:
    """Render deterministic stylized SVG barcode bars from a SHA-256 digest."""
    digest = (
        hashlib.sha256(seed.encode()).digest()
        + hashlib.sha256(f"{seed}:bar".encode()).digest()
    )
    step = width / BARCODE_BAR_COUNT
    bars: list[str] = []
    for idx in range(BARCODE_BAR_COUNT):
        byte = digest[idx]
        bar_w = max(2, int(step * (0.28 + 0.52 * (byte / 255.0))))
        bar_x = x + int(idx * step)
        bars.append(
            f'    <rect x="{bar_x}" y="{y}" width="{bar_w}" '
            f'height="{height}" fill="#f8f5ee"/>'
        )
    return '  <g data-role="barcode">\n' + "\n".join(bars) + "\n  </g>"


def render_listening_receipt_svg(
    card: cmp_types.TasteCard,
    *,
    title: str = "LISTENSMITH RECEIPT",
    top: int = 10,
) -> str:
    """Render an offline 9:16 (540x960) vertical listening receipt SVG."""
    if not MIN_RECEIPT_TOP <= top <= MAX_RECEIPT_TOP:
        raise ValueError(
            f"top must be between {MIN_RECEIPT_TOP} and {MAX_RECEIPT_TOP}, got {top}"
        )

    section_label, rows = _receipt_rows(card, top)
    left_x = 44
    right_x = RECEIPT_WIDTH - 44

    row_lines: list[str] = []
    if not rows:
        row_lines.append(
            f'  <text x="{RECEIPT_WIDTH // 2}" y="420" text-anchor="middle" '
            f'font-family="{FONT_MONO}" font-size="16" fill="#94a3b8">'
            "No plays recorded</text>"
        )
    else:
        available_h = 540
        row_step = min(48, available_h // len(rows))
        start_y = 210
        for idx, (primary, secondary, plays) in enumerate(rows):
            ry = start_y + idx * row_step
            label_raw = f"{primary} — {secondary}" if secondary else primary
            label = _escape(_truncate(label_raw, 34))
            row_lines.append(
                f'  <text x="{left_x}" y="{ry}" font-family="{FONT_MONO}" '
                f'font-size="14" fill="#94a3b8">{idx + 1:02d}</text>\n'
                f'  <text x="{left_x + 30}" y="{ry}" font-family="{FONT_MONO}" '
                f'font-size="14" fill="#f8f5ee">{label}</text>\n'
                f'  <text x="{right_x}" y="{ry}" text-anchor="end" '
                f'font-family="{FONT_MONO}" font-size="14" fill="#fbbf24">'
                f"{plays:,}</text>"
            )

    barcode_seed = f"{card.label}:{card.total_plays}:{len(rows)}"
    barcode = _render_barcode_svg(
        barcode_seed, x=70, y=840, width=RECEIPT_WIDTH - 140, height=64
    )
    escaped_title = _escape(_truncate(title, 30))
    escaped_label = _escape(_truncate(card.label, 38))
    rows_block = "\n".join(row_lines)

    return (
        f'<svg xmlns="{SVG_NS}" width="{RECEIPT_WIDTH}" height="{RECEIPT_HEIGHT}" '
        f'viewBox="0 0 {RECEIPT_WIDTH} {RECEIPT_HEIGHT}">\n'
        "  <defs>\n"
        '    <linearGradient id="receipt-sunset" x1="0%" y1="0%" x2="100%" y2="0%">\n'
        '      <stop offset="0%" stop-color="#fbbf24"/>\n'
        '      <stop offset="100%" stop-color="#fb7185"/>\n'
        "    </linearGradient>\n"
        "  </defs>\n"
        f'  <rect width="{RECEIPT_WIDTH}" height="{RECEIPT_HEIGHT}" fill="#0b0d14"/>\n'
        f'  <rect x="20" y="20" width="{RECEIPT_WIDTH - 40}" '
        f'height="{RECEIPT_HEIGHT - 40}" rx="16" fill="#141826" '
        'stroke="#262c40" stroke-width="1.5"/>\n'
        f'  <rect x="20" y="20" width="{RECEIPT_WIDTH - 40}" height="6" '
        'rx="3" fill="url(#receipt-sunset)"/>\n'
        f'  <text x="{RECEIPT_WIDTH // 2}" y="76" text-anchor="middle" '
        f'font-family="{FONT_MONO}" font-size="22" font-weight="700" '
        f'fill="#f8f5ee">{escaped_title}</text>\n'
        f'  <text x="{RECEIPT_WIDTH // 2}" y="106" text-anchor="middle" '
        f'font-family="{FONT_MONO}" font-size="14" fill="#94a3b8">'
        f"{escaped_label}</text>\n"
        f'  <line x1="{left_x}" y1="128" x2="{right_x}" y2="128" '
        'stroke="#262c40" stroke-dasharray="6,6"/>\n'
        f'  <text x="{left_x}" y="160" font-family="{FONT_MONO}" '
        f'font-size="12" font-weight="700" fill="#fbbf24">{section_label}</text>\n'
        f'  <text x="{right_x}" y="160" text-anchor="end" '
        f'font-family="{FONT_MONO}" font-size="12" font-weight="700" '
        'fill="#fbbf24">PLAYS</text>\n'
        f"{rows_block}\n"
        f'  <line x1="{left_x}" y1="760" x2="{right_x}" y2="760" '
        'stroke="#262c40" stroke-dasharray="6,6"/>\n'
        f'  <text x="{left_x}" y="796" font-family="{FONT_MONO}" '
        'font-size="16" font-weight="700" fill="#f8f5ee">TOTAL PLAYS</text>\n'
        f'  <text x="{right_x}" y="796" text-anchor="end" '
        f'font-family="{FONT_MONO}" font-size="16" font-weight="700" '
        f'fill="#fbbf24">{card.total_plays:,}</text>\n'
        f"{barcode}\n"
        "</svg>"
    )


def _md_inline(text: str) -> str:
    """Collapse CR/LF line breaks so untrusted labels cannot break Markdown lines."""
    return text.replace("\r", " ").replace("\n", " ")


def _md_cell(text: str) -> str:
    """Escape pipe characters and line breaks for safe Markdown table cells."""
    return _md_inline(text).replace("|", r"\|")


def _render_md_recs(heading: str, items: tuple[cmp_types.CardArtist, ...]) -> list[str]:
    """Render one Markdown recommendations section."""
    lines = [f"### {_md_inline(heading)}", ""]
    if not items:
        lines.append("_No recommendations yet._")
    else:
        for item in items:
            lines.append(
                f"- **{_md_inline(item.artist)}** ({_format_plays(item.plays)})"
            )
    lines.append("")
    return lines


def render_compare_markdown(report: cmp_types.CompareReport) -> str:
    """Render a taste comparison report as clean GitHub-flavored Markdown."""
    left_lbl = _md_inline(report.left_label)
    right_lbl = _md_inline(report.right_label)
    lines = [
        f"# Taste Blend: {left_lbl} & {right_lbl}",
        "",
        f"- **Compatibility:** {report.compatibility_pct:.1f}%",
        f"- **Tier:** {_md_inline(report.tier)}",
        f"- **Shared artists:** {report.shared_count}",
        "",
        "## Shared Artists",
        "",
    ]
    if not report.shared_artists:
        lines.extend(["_No shared artists yet._", ""])
    else:
        left_h = _md_cell(report.left_label)
        right_h = _md_cell(report.right_label)
        lines.extend(
            [
                f"| Artist | {left_h} | {right_h} |",
                "| --- | ---: | ---: |",
            ]
        )
        for shared in report.shared_artists:
            lines.append(
                f"| {_md_cell(shared.artist)} | "
                f"{shared.left_plays:,} | {shared.right_plays:,} |"
            )
        lines.append("")

    lines.extend(["## Recommendations", ""])
    lines.extend(
        _render_md_recs(f"For {report.left_label}", report.recommended_for_left)
    )
    lines.extend(
        _render_md_recs(f"For {report.right_label}", report.recommended_for_right)
    )
    return "\n".join(lines).rstrip() + "\n"


def _render_html_recs(heading: str, items: tuple[cmp_types.CardArtist, ...]) -> str:
    """Render one HTML recommendations column."""
    escaped_heading = _escape(heading)
    if not items:
        body = '<p class="empty">No recommendations yet.</p>'
    else:
        rows = "".join(
            f'<li><span class="name">{_escape(item.artist)}</span>'
            f'<span class="plays">{_escape(_format_plays(item.plays))}</span></li>'
            for item in items
        )
        body = f'<ul class="rec-list">{rows}</ul>'
    return f'<div class="rec-col"><h3>{escaped_heading}</h3>{body}</div>'


def render_compare_html(report: cmp_types.CompareReport) -> str:
    """Render a self-contained dark-mode offline HTML Blend comparison card."""
    left_esc = _escape(report.left_label)
    right_esc = _escape(report.right_label)
    tier_esc = _escape(report.tier)
    pct_clamped = max(0.0, min(100.0, report.compatibility_pct))

    if not report.shared_artists:
        shared_html = '<p class="empty">No shared artists yet.</p>'
    else:
        shared_rows = "".join(
            "<tr>"
            f"<td>{_escape(s.artist)}</td>"
            f'<td class="num">{s.left_plays:,}</td>'
            f'<td class="num">{s.right_plays:,}</td>'
            "</tr>"
            for s in report.shared_artists
        )
        shared_html = (
            "<table><thead><tr>"
            f'<th>Artist</th><th class="num">{left_esc}</th>'
            f'<th class="num">{right_esc}</th>'
            f"</tr></thead><tbody>{shared_rows}</tbody></table>"
        )

    left_recs = _render_html_recs(
        f"For {report.left_label}", report.recommended_for_left
    )
    right_recs = _render_html_recs(
        f"For {report.right_label}", report.recommended_for_right
    )

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  <title>Taste Blend — {left_esc} &amp; {right_esc}</title>\n"
        "  <style>\n"
        "    :root { color-scheme: dark; }\n"
        "    body { margin: 0; padding: 24px; background: #0b0d14; color: #f8f5ee; "
        f"font-family: {FONT_SANS}; }}\n"
        "    .card { max-width: 760px; margin: 0 auto; background: #141826; "
        "border: 1px solid #262c40; border-radius: 16px; padding: 28px; }\n"
        "    .header { display: flex; justify-content: space-between; "
        "align-items: baseline; flex-wrap: wrap; gap: 12px; }\n"
        "    h1 { margin: 0; font-size: 24px; color: #f8f5ee; }\n"
        "    .badge { display: inline-block; padding: 4px 12px; border-radius: 999px; "
        "background: #fbbf2422; color: #fbbf24; font-size: 13px; font-weight: 600; }\n"
        "    .score { font-size: 48px; font-weight: 800; margin: 18px 0 8px; "
        "color: #fbbf24; }\n"
        "    .bar { height: 10px; background: #1e2438; border-radius: 999px; "
        "overflow: hidden; margin-bottom: 10px; }\n"
        "    .bar-fill { height: 100%; background: linear-gradient(90deg, #fbbf24, "
        "#f97316, #fb7185); }\n"
        "    .meta { color: #94a3b8; font-size: 14px; margin: 0 0 24px; }\n"
        "    h2 { font-size: 16px; margin: 24px 0 12px; color: #f8f5ee; }\n"
        "    h3 { font-size: 14px; margin: 0 0 10px; color: #fbbf24; }\n"
        "    table { width: 100%; border-collapse: collapse; font-size: 14px; }\n"
        "    th, td { padding: 8px 10px; border-bottom: 1px solid #262c40; "
        "text-align: left; }\n"
        "    .num { text-align: right; font-variant-numeric: tabular-nums; }\n"
        "    .recs { display: grid; grid-template-columns: repeat(auto-fit, "
        "minmax(260px, 1fr)); gap: 18px; }\n"
        "    .rec-col { background: #0b0d14; border: 1px solid #262c40; "
        "border-radius: 12px; padding: 16px; }\n"
        "    .rec-list { list-style: none; padding: 0; margin: 0; }\n"
        "    .rec-list li { display: flex; justify-content: space-between; gap: 10px; "
        "padding: 6px 0; border-bottom: 1px solid #262c40; font-size: 14px; }\n"
        "    .rec-list li:last-child { border-bottom: none; }\n"
        "    .plays, .empty { color: #94a3b8; font-size: 13px; }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        '  <main class="card">\n'
        '    <div class="header">\n'
        f"      <h1>{left_esc} &amp; {right_esc}</h1>\n"
        f'      <span class="badge">{tier_esc}</span>\n'
        "    </div>\n"
        f'    <div class="score">{report.compatibility_pct:.1f}%</div>\n'
        '    <div class="bar">'
        f'<div class="bar-fill" style="width: {pct_clamped:.1f}%"></div></div>\n'
        f'    <p class="meta">{report.shared_count:,} shared artists</p>\n'
        "    <h2>Shared Obsessions</h2>\n"
        f"    {shared_html}\n"
        "    <h2>Recommendations</h2>\n"
        f'    <div class="recs">{left_recs}{right_recs}</div>\n'
        "  </main>\n"
        "</body>\n"
        "</html>\n"
    )
