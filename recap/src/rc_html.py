"""Graphical, self-contained offline HTML renderer for `listensmith recap`.

Produces one standalone HTML poster/story document with zero external network requests:
vivid gradient hero banner, inline SVG persona emblems, collectible Top Artist trading
cards with optional cached artist photos and monthly sparklines, color-coded 24-hour
listening clock, album completion SVG rings with optional cover thumbnails, Guess-Your-#1
trivia, Story Mode deck with progress bar and auto-play, Plays/Time live toggle, and a
Spotify-style Share Summary modal (copy text + offline Canvas PNG card export).

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import html
import json

from rc_art import EMPTY_ART, RecapArt
from rc_html_assets import CARD_THEMES, HTML_CSS, HTML_SCRIPT, PERSONA_SVGS
from rc_render import format_duration
from rc_stats import ArtistCard, RecapReport, TrackMoment


def _esc(text: str) -> str:
    """HTML-escape `text`, including quotes."""
    return html.escape(text, quote=True)


def _safe_image_uri(uri: str | None) -> str | None:
    """Return `uri` only when it is an inline `data:image/` URI."""
    if uri is not None and uri.startswith("data:image/"):
        return uri
    return None


def _safe_json_for_script(payload: dict[str, object]) -> str:
    """Serialize `payload` so it cannot prematurely close a `<script>` element."""
    raw = json.dumps(payload, ensure_ascii=False)
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _sparkline_svg(monthly_counts: tuple[tuple[str, int], ...], stroke: str) -> str:
    """Tiny inline SVG sparkline of an artist's monthly play counts."""
    values = [c for _, c in monthly_counts]
    peak = max(values) or 1
    if len(values) == 1:
        pts = f"4,26 116,{26 - round(20 * values[0] / peak)}"
    else:
        step = 112 / (len(values) - 1)
        pts = " ".join(
            f"{4 + round(i * step, 1)},{26 - round(20 * v / peak, 1)}"
            for i, v in enumerate(values)
        )
    return (
        f'<svg class="spark" viewBox="0 0 120 30" aria-hidden="true">'
        f'<polyline fill="none" stroke="{stroke}" stroke-width="2.5" '
        f'stroke-linecap="round" stroke-linejoin="round" points="{pts}"/></svg>'
    )


def _one_artist_card(
    idx: int,
    card: ArtistCard,
    grad: str,
    accent: str,
    photo_uri: str | None,
) -> str:
    """HTML for one Top Artist trading card with optional cached portrait."""
    spark = _sparkline_svg(card.monthly_counts, accent)
    months = " · ".join(f"{m}: {c}" for m, c in card.monthly_counts)
    safe_photo = _safe_image_uri(photo_uri)
    banner_cls = "card-banner has-photo" if safe_photo else "card-banner"
    photo_html = (
        f'<img class="card-photo" src="{_esc(safe_photo)}" alt="" /><span class="card-scrim"></span>'
        if safe_photo
        else ""
    )
    first_heard = (
        _esc(card.first_heard_date) if card.first_heard_date is not None else "—"
    )
    return (
        f'<article class="card trading reveal-card" '
        f'data-count="{card.listens}" data-time="{card.seconds}">'
        f'<div class="{banner_cls}" style="background:{grad}">{photo_html}'
        f'<span class="rank">#{idx}</span>'
        f'<span class="days-pill">{card.distinct_days}d active</span></div>'
        f'<div class="card-body"><h3>{_esc(card.artist)}</h3>'
        f'<div class="pills"><span class="pill">{card.listens} plays</span>'
        f'<span class="pill">{_esc(format_duration(card.seconds))}</span></div>'
        f'<p class="meta">Top track: <strong>{_esc(card.top_track)}</strong></p>'
        f'<p class="meta">First heard: {first_heard}</p>'
        f"{spark}"
        f"<details><summary>Listening receipt</summary>"
        f'<p class="receipt">{_esc(months)}</p></details></div></article>'
    )


def _artist_cards_html(report: RecapReport, art: RecapArt) -> str:
    """Render colorful collectible Top Artist trading cards with sparklines & photos."""
    items: list[str] = []
    for idx, card in enumerate(report.top_artists[:5], 1):
        grad, accent = CARD_THEMES[(idx - 1) % len(CARD_THEMES)]
        items.append(
            _one_artist_card(
                idx, card, grad, accent, art.artist_photos.get(card.artist)
            )
        )
    return "\n".join(items)


def _moment_html(label: str, moment: TrackMoment | None, art: RecapArt) -> str:
    """Render Intro or Closing Track moment card with optional album cover thumb."""
    if moment is None:
        return (
            f'<div class="moment"><div>'
            f'<div class="moment-lbl">{_esc(label)}</div>'
            f'<div class="moment-title">—</div>'
            f'<div class="meta">No timed plays</div></div></div>'
        )
    cover = _safe_image_uri(
        art.album_covers.get((moment.artist, moment.album))
        if moment.album is not None
        else None
    )
    thumb = f'<img class="moment-art" src="{_esc(cover)}" alt="" />' if cover else ""
    return (
        f'<div class="moment">{thumb}<div>'
        f'<div class="moment-lbl">{_esc(label)} · {_esc(moment.date)}</div>'
        f'<div class="moment-title">{_esc(moment.track)}</div>'
        f'<div class="meta">{_esc(moment.artist)}</div></div></div>'
    )


def _chip_panel(
    title: str, items: tuple[tuple[str, int, int], ...], *, slide: bool
) -> str:
    """Render one Sources or Devices chip panel."""
    chips = "".join(
        f'<div class="era-chip">'
        f'<div class="era-artist">{_esc(label)}</div>'
        f'<div class="era-sub">{listens} plays · {_esc(format_duration(seconds))}</div></div>'
        for label, listens, seconds in items
    )
    cls = "panel slide" if slide else "panel"
    return f'<section class="{cls}"><h2>{title}</h2><div class="era-grid">{chips}</div></section>'


def _sources_and_devices_html(report: RecapReport) -> str:
    """Render Sources and optional Devices chip panels, side by side when both exist."""
    panels: list[tuple[str, tuple[tuple[str, int, int], ...]]] = []
    if report.sources:
        panels.append(
            ("Sources", tuple((s.label, s.listens, s.seconds) for s in report.sources))
        )
    if report.devices:
        panels.append(
            ("Devices", tuple((d.label, d.listens, d.seconds) for d in report.devices))
        )
    if not panels:
        return ""
    if len(panels) == 1:
        title, items = panels[0]
        return _chip_panel(title, items, slide=True)
    inner = "".join(_chip_panel(title, items, slide=False) for title, items in panels)
    return f'<div class="grid2 slide">{inner}</div>'


def _hour_color(hour: int) -> str:
    """Palette color for hour-of-day band (night/dawn/day/evening)."""
    if hour >= 22 or hour < 5:
        return "#a78bfa"
    if hour < 12:
        return "#fbbf24"
    if hour < 17:
        return "#2dd4bf"
    return "#fb7185"


def _clock_svg(by_hour: tuple[tuple[int, int], ...]) -> str:
    """24-hour color-coded listening rhythm SVG bar chart."""
    peak = max((c for _, c in by_hour), default=1) or 1
    bars: list[str] = []
    for hour, count in by_hour:
        height = max(3, round(86 * count / peak)) if count > 0 else 2
        x = 6 + hour * 18
        y = 94 - height
        color = _hour_color(hour) if count > 0 else "rgba(255,255,255,0.08)"
        bars.append(
            f'<rect x="{x}" y="{y}" width="12" height="{height}" rx="4" fill="{color}">'
            f"<title>{hour:02d}:00 — {count} listens</title></rect>"
        )
    labels = "".join(
        f'<text x="{12 + h * 18}" y="112" text-anchor="middle" fill="#94a3b8" font-size="9">{h:02d}</text>'
        for h in (0, 6, 12, 18, 23)
    )
    return f'<svg class="clock-svg" viewBox="0 0 444 120" role="img" aria-label="Listens by hour">{"".join(bars)}{labels}</svg>'


def _album_rings_html(report: RecapReport, art: RecapArt) -> str:
    """Render Top Albums with optional cover thumbnail and inline SVG track ring."""
    max_tracks = max((a.distinct_tracks for a in report.top_albums), default=1) or 1
    rows: list[str] = []
    for alb in report.top_albums[:6]:
        pct = min(100, round(100 * alb.distinct_tracks / max_tracks))
        dash = round(94.2 * pct / 100, 1)
        cover = _safe_image_uri(art.album_covers.get((alb.artist, alb.album)))
        thumb = (
            f'<img class="album-thumb" src="{_esc(cover)}" alt="" />' if cover else ""
        )
        rows.append(
            f'<li class="album-row" data-count="{alb.listens}" data-time="{alb.seconds}">'
            f'<span class="album-lead">{thumb}'
            f'<svg class="ring" viewBox="0 0 36 36" aria-hidden="true">'
            f'<circle cx="18" cy="18" r="15" fill="none" stroke="rgba(255,255,255,0.1)" stroke-width="3.5"/>'
            f'<circle cx="18" cy="18" r="15" fill="none" stroke="#34d399" stroke-width="3.5" '
            f'stroke-dasharray="{dash} 94.2" stroke-linecap="round" transform="rotate(-90 18 18)"/>'
            f'<text x="18" y="21" text-anchor="middle" fill="#f8fafc" font-size="10" font-weight="700">{alb.distinct_tracks}</text></svg></span>'
            f'<span class="name"><strong>{_esc(alb.album)}</strong>'
            f'<span class="sub">{_esc(alb.artist)}</span></span>'
            f'<span class="metric">{alb.listens} plays · {_esc(format_duration(alb.seconds))}</span></li>'
        )
    return "\n".join(rows)


def _bars_html(pairs: tuple[tuple[str, int], ...], color: str) -> str:
    """Render vivid proportional horizontal bar rows."""
    peak = max((v for _, v in pairs), default=1) or 1
    return "\n".join(
        f'<div class="bar-row"><span class="bar-label">{_esc(label)}</span>'
        f'<div class="bar-track"><div class="bar-fill" style="width:{round(100 * value / peak)}%;background:{color}"></div></div>'
        f'<span class="bar-val">{value}</span></div>'
        for label, value in pairs
    )


def _tracks_html(report: RecapReport) -> str:
    """Render ranked Top Tracks rows."""
    return "\n".join(
        f'<li data-count="{t.listens}" data-time="{t.seconds}"><span class="track-num">{idx}</span>'
        f'<span class="name"><strong>{_esc(t.track)}</strong>'
        f'<span class="sub">{_esc(t.artist)}</span></span>'
        f'<span class="metric">{t.listens} plays · {_esc(format_duration(t.seconds))}</span></li>'
        for idx, t in enumerate(report.top_tracks[:8], 1)
    )


def _eras_html(report: RecapReport) -> str:
    """Render Monthly Movement era pills."""
    return "\n".join(
        f'<div class="era-chip"><div class="era-month">{_esc(m.month)}</div>'
        f'<div class="era-artist">{_esc(m.top_artist)}</div>'
        f'<div class="era-sub">{m.listens} plays · {_esc(m.top_track)}</div></div>'
        for m in report.monthly
    )


def _trivia_html(report: RecapReport) -> str:
    """Render Guess-Your-#1 interactive trivia slide when at least 2 artists exist."""
    if len(report.top_artists) < 2:
        return ""
    winner = report.top_artists[0].artist
    choices = sorted((c.artist for c in report.top_artists[:4]), key=str.casefold)
    buttons = "".join(
        f'<button class="trivia-choice" type="button" '
        f'data-answer="{"true" if name == winner else "false"}">{_esc(name)}</button>'
        for name in choices
    )
    return (
        f'<section class="panel slide"><h2>Guess Your #1 Artist</h2>'
        f'<p class="meta">Before scrolling further — who took the crown for {_esc(report.period)}?</p>'
        f'<div class="trivia-grid">{buttons}</div>'
        f'<p class="trivia-result" id="trivia-result" aria-live="polite"></p></section>'
    )


def _hero_art_uri(report: RecapReport, art: RecapArt) -> str | None:
    """Best single embedded image for the Share Summary card."""
    for card in report.top_artists[:5]:
        uri = _safe_image_uri(art.artist_photos.get(card.artist))
        if uri is not None:
            return uri
    for alb in report.top_albums[:6]:
        uri = _safe_image_uri(art.album_covers.get((alb.artist, alb.album)))
        if uri is not None:
            return uri
    return None


def _share_modal_html(report: RecapReport, hero_art: str | None) -> str:
    """Render Spotify-style Share Summary modal with copy-text and PNG export."""
    artists_li = "".join(f"<li>{_esc(c.artist)}</li>" for c in report.top_artists[:5])
    tracks_li = "".join(f"<li>{_esc(t.track)}</li>" for t in report.top_tracks[:5])
    art_img = (
        f'<img class="share-art" src="{_esc(hero_art)}" alt="" />' if hero_art else ""
    )
    top_alb = (
        f"{report.top_albums[0].album} — {report.top_albums[0].artist}"
        if report.top_albums
        else "Offline Listensmith"
    )
    return (
        f'<div class="modal-backdrop" id="share-modal" role="dialog" aria-modal="true" aria-label="Share Recap Summary">'
        f'<div class="share-dialog"><div class="share-card">'
        f'<div class="share-head"><div><div class="hero-eyebrow">Listensmith Recap</div>'
        f'<h3 style="margin:2px 0 0;font-size:1.45rem">{_esc(report.period)} in Sound</h3>'
        f'<div style="font-size:0.84rem;font-weight:700">{report.total_listens} listens · {_esc(format_duration(report.total_seconds))}</div></div>'
        f"{art_img}</div>"
        f'<div class="share-cols"><div><h4>Top Artists</h4><ol>{artists_li}</ol></div>'
        f"<div><h4>Top Tracks</h4><ol>{tracks_li}</ol></div></div>"
        f'<div class="share-foot"><span>{_esc(report.persona.name)}</span><span>{_esc(top_alb)}</span></div></div>'
        f'<div class="share-actions"><span class="share-status" id="share-status" role="status" aria-live="polite"></span>'
        f'<button class="btn" id="share-copy" type="button">Copy Summary</button>'
        f'<button class="btn active" id="share-png" type="button">Download PNG</button>'
        f'<button class="btn" id="share-close" type="button">Close</button></div></div></div>'
    )


def _summary_payload(report: RecapReport, hero_art: str | None) -> dict[str, object]:
    """Compact JSON payload embedded in the page for Share and interactive controls."""
    return {
        "period": report.period,
        "rankBy": report.rank_by,
        "totalListens": report.total_listens,
        "duration": format_duration(report.total_seconds),
        "persona": report.persona.name,
        "topAlbum": (
            f"{report.top_albums[0].album} — {report.top_albums[0].artist}"
            if report.top_albums
            else None
        ),
        "heroArt": hero_art,
        "topArtists": [
            {
                "artist": c.artist,
                "plays": c.listens,
                "duration": format_duration(c.seconds),
            }
            for c in report.top_artists[:5]
        ],
        "topTracks": [
            {"track": t.track, "artist": t.artist, "plays": t.listens}
            for t in report.top_tracks[:5]
        ],
    }


def render_html(report: RecapReport, *, art: RecapArt = EMPTY_ART) -> str:
    """Render `report` as a single self-contained graphical offline HTML document."""
    emblem = PERSONA_SVGS.get(report.persona.name, PERSONA_SVGS["Explorer"])
    hero_art = _hero_art_uri(report, art)
    time_machine = ""
    if report.yearly_history:
        yr_items = "".join(
            f'<div class="era-chip"><div class="era-month">{y.year}</div>'
            f'<div class="era-artist">{_esc(y.top_artist)}</div>'
            f'<div class="era-sub">{y.listens} plays · {_esc(format_duration(y.seconds))}</div></div>'
            for y in report.yearly_history
        )
        time_machine = (
            f'<section class="panel slide"><h2>Time Machine</h2>'
            f'<div class="era-grid">{yr_items}</div></section>'
        )
    metric_label = "Metric: Plays" if report.rank_by == "count" else "Metric: Time"
    summary_json = _safe_json_for_script(_summary_payload(report, hero_art))
    if report.busiest_day is not None:
        busiest_lbl = f"Busiest Day · {_esc(report.busiest_day[0])}"
        busiest_val = f"{report.busiest_day[1]} listens"
    else:
        busiest_lbl = "Busiest Day"
        busiest_val = "—"

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Listensmith Recap — {_esc(report.period)}</title>
  <style>{HTML_CSS}</style>
</head>
<body>
  <main>
    <div class="toolbar">
      <div class="meta">Offline Listensmith Recap · ranked by <strong>{_esc(report.rank_by)}</strong></div>
      <div class="toolbar-btns">
        <button class="btn" id="story-toggle" type="button">Story Mode: OFF</button>
        <button class="btn" id="reveal-toggle" type="button">Reveal Mode: OFF</button>
        <button class="btn" id="metric-toggle" type="button">{metric_label}</button>
        <button class="btn share-btn" id="share-open" type="button">Share Summary</button>
      </div>
    </div>

    <div class="story-bar" id="story-bar" aria-hidden="true"></div>
    <div class="story-nav">
      <button class="btn" id="prev-slide" type="button">← Prev</button>
      <span class="meta" id="slide-counter">1 / 7</span>
      <button class="btn" id="auto-play" type="button">Auto-Play</button>
      <button class="btn" id="next-slide" type="button">Next →</button>
    </div>

    <section class="hero-banner slide is-active-slide">
      <div>
        <div class="hero-eyebrow">Listensmith Recap</div>
        <h1>{_esc(report.period)} in Sound</h1>
        <div class="hero-stats">
          <span class="hero-pill">{report.total_listens} listens</span>
          <span class="hero-pill">{_esc(format_duration(report.total_seconds))}</span>
          <span class="hero-pill">{report.distinct_artists} artists · {report.distinct_albums} albums</span>
          <span class="hero-pill">{report.longest_streak_days}-day streak</span>
        </div>
      </div>
      <div class="persona-badge">
        {emblem}
        <div>
          <div class="persona-name">{_esc(report.persona.name)}</div>
          <div class="persona-why">{_esc(report.persona.reason)}</div>
        </div>
      </div>
    </section>

    {_trivia_html(report)}

    <section class="panel slide">
      <h2>Opening &amp; Closing Moments</h2>
      <div class="moments">
        {_moment_html("Intro Track", report.intro_track, art)}
        {_moment_html("Closing Track", report.closing_track, art)}
        <div class="moment"><div>
          <div class="moment-lbl">{busiest_lbl}</div>
          <div class="moment-title">{busiest_val}</div>
          <div class="meta">{report.active_days} active days · {report.new_artists} new artists</div>
        </div></div>
      </div>
    </section>

    {_sources_and_devices_html(report)}

    <section class="slide">
      <h2>Top Artist Trading Cards</h2>
      <div class="cards">{_artist_cards_html(report, art)}</div>
    </section>

    <div class="grid2 slide">
      <section class="panel"><h2>Top Albums (Track Rings)</h2><ul class="albums">{_album_rings_html(report, art)}</ul></section>
      <section class="panel"><h2>Top Tracks</h2><ol class="ranked">{_tracks_html(report)}</ol></section>
    </div>

    <div class="grid2 slide">
      <section class="panel">
        <h2>24-Hour Listening Clock</h2>
        {_clock_svg(report.by_hour)}
        <div class="legend">
          <span><i class="dot" style="background:#fbbf24"></i>Morning</span>
          <span><i class="dot" style="background:#2dd4bf"></i>Afternoon</span>
          <span><i class="dot" style="background:#fb7185"></i>Evening</span>
          <span><i class="dot" style="background:#a78bfa"></i>Late Night</span>
        </div>
      </section>
      <section class="panel">
        <h2>Weekday Rhythm</h2>
        {_bars_html(report.by_weekday, "linear-gradient(90deg,#38bdf8,#8b5cf6)")}
      </section>
    </div>

    <section class="panel slide">
      <h2>Monthly Eras</h2>
      <div class="era-grid">{_eras_html(report)}</div>
    </section>

    {time_machine}
  </main>
  {_share_modal_html(report, hero_art)}
  <script type="application/json" id="recap-summary">{summary_json}</script>
  <script>{HTML_SCRIPT}</script>
</body>
</html>
"""
