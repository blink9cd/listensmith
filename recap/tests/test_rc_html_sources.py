"""Tests for HTML Sources breakdown and nullable timed fields in rc_html and rc_art."""

from __future__ import annotations

import dataclasses
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recap  # noqa: E402, F401 - puts recap/src and shared modules on sys.path
import rc_art  # noqa: E402
import rc_html  # noqa: E402
import rc_stats  # noqa: E402


class HtmlSourcesAndNullableTimedTest(unittest.TestCase):
    def test_render_html_shows_sources_and_handles_null_timed_fields(self) -> None:
        win_start = int(
            datetime.datetime(2026, 2, 1, 0, tzinfo=datetime.UTC).timestamp()
        )
        win_end = int(
            datetime.datetime(2026, 2, 5, 12, tzinfo=datetime.UTC).timestamp()
        )
        untimed_listens = (
            rc_stats.Listen(
                listened_at=None,
                artist="Pocket <Band>",
                track="Sync & Go",
                album="Travel LP",
                duration_seconds=240,
                file_path=None,
                catalog_id=None,
                recording_mbid=None,
                source="iphone_sync",
                timed=False,
                window_start=win_start,
                window_end=win_end,
            ),
        )
        untimed_report = rc_stats.build_recap(
            untimed_listens, period_label="2026", tz=datetime.UTC
        )
        assert untimed_report is not None
        self.assertIsNone(untimed_report.intro_track)
        self.assertIsNone(untimed_report.closing_track)
        self.assertIsNone(untimed_report.busiest_day)
        self.assertIsNone(untimed_report.top_artists[0].first_heard_date)

        # rc_art must safely handle None intro_track and closing_track.
        art = rc_art.load_recap_art(untimed_report, untimed_listens, paths=None)
        self.assertEqual(art, rc_art.EMPTY_ART)

        html_out = rc_html.render_html(untimed_report, art=art)
        self.assertIn("Sources", html_out)
        self.assertIn("iPhone (Finder Sync)", html_out)
        self.assertIn("1 plays", html_out)
        self.assertIn("4m", html_out)
        self.assertIn("First heard: —", html_out)

        # Source labels with HTML metacharacters must be escaped via _esc.
        escaped_report = dataclasses.replace(
            untimed_report,
            sources=(
                rc_stats.SourceSummary("scrobbler", "Mac (Apple Music)", 2, 420),
                rc_stats.SourceSummary("custom", "iPhone <Sync> & Dock", 1, 240),
            ),
        )
        escaped_html = rc_html.render_html(escaped_report)
        self.assertIn("Mac (Apple Music)", escaped_html)
        self.assertIn("iPhone &lt;Sync&gt; &amp; Dock", escaped_html)
        self.assertNotIn("iPhone <Sync> & Dock", escaped_html)

        no_sources = dataclasses.replace(untimed_report, sources=())
        self.assertNotIn("<h2>Sources</h2>", rc_html.render_html(no_sources))

    def test_render_html_escapes_and_validates_image_uris(self) -> None:
        ts = int(datetime.datetime(2026, 3, 1, 10, tzinfo=datetime.UTC).timestamp())
        listens = (
            rc_stats.Listen(
                listened_at=ts,
                artist="Safe Artist",
                track="Track One",
                album="Album One",
                duration_seconds=180,
                file_path=None,
                catalog_id=None,
                recording_mbid=None,
            ),
        )
        report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
        assert report is not None

        # Non-data:image/ URIs (e.g. javascript: or http:) are rejected.
        bad_art = rc_art.RecapArt(
            artist_photos={"Safe Artist": 'javascript:alert("x")'},
            album_covers={
                ("Safe Artist", "Album One"): "https://example.invalid/a.jpg"
            },
        )
        bad_html = rc_html.render_html(report, art=bad_art)
        self.assertNotIn("javascript:", bad_html)
        self.assertNotIn("https://example.invalid", bad_html)
        self.assertNotIn('class="card-photo"', bad_html)
        self.assertNotIn('class="moment-art"', bad_html)
        self.assertNotIn('class="album-thumb"', bad_html)
        self.assertNotIn('class="share-art"', bad_html)

        # Valid data:image/ URIs are HTML-attribute-escaped.
        quoted_uri = 'data:image/png;base64,AAA"onerror="alert(1)'
        quoted_art = rc_art.RecapArt(
            artist_photos={"Safe Artist": quoted_uri},
            album_covers={("Safe Artist", "Album One"): quoted_uri},
        )
        quoted_html = rc_html.render_html(report, art=quoted_art)
        self.assertNotIn('"onerror="', quoted_html)
        self.assertIn("&quot;onerror=&quot;", quoted_html)
        self.assertIn("minmax(min(310px,100%),1fr)", quoted_html)
        self.assertIn("@media (max-width: 680px)", quoted_html)

    def test_render_html_includes_share_modal_focus_trap_escape_and_responsive_css(
        self,
    ) -> None:
        ts = int(datetime.datetime(2026, 3, 1, 10, tzinfo=datetime.UTC).timestamp())
        listens = (
            rc_stats.Listen(
                listened_at=ts,
                artist="Safe Artist",
                track="Track One",
                album="Album One",
                duration_seconds=180,
                file_path=None,
                catalog_id=None,
                recording_mbid=None,
            ),
        )
        report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
        assert report is not None
        rendered = rc_html.render_html(report)

        # M11: modal Escape checked before story-mode, focus management, and Tab trap.
        modal_check_idx = rendered.index('if (modal.classList.contains("is-open"))')
        story_check_idx = rendered.index(
            'if (!document.body.classList.contains("story-mode")) return;'
        )
        self.assertLess(modal_check_idx, story_check_idx)
        self.assertIn("shareCloseBtn.focus();", rendered)
        self.assertIn("shareOpenBtn.focus();", rendered)
        self.assertIn('if (ev.key === "Tab")', rendered)

        # L4: focus-visible outline and responsive .share-cols wrapping/collapse.
        self.assertIn(
            "button:focus-visible, summary:focus-visible, [tabindex]:focus-visible "
            "{ outline: 2px solid var(--accent); outline-offset: 2px; }",
            rendered,
        )
        self.assertIn(
            ".share-cols > div { min-width: 0; overflow-wrap: anywhere; }", rendered
        )
        self.assertIn(
            "@media (max-width: 480px) { .share-cols { grid-template-columns: 1fr; } }",
            rendered,
        )

        # R3 M10: Tab trap catches focus outside #share-modal before wrapping.
        self.assertIn("if (!modal.contains(document.activeElement))", rendered)
        self.assertIn("(ev.shiftKey ? last : first).focus();", rendered)

        # R3 M11: WCAG AA contrast scrims on pills/footer & readable gradient stops.
        self.assertIn(
            ".hero-pill { background:rgba(11,13,20,0.72); color:#f8f5ee;", rendered
        )
        self.assertIn(
            ".days-pill { background:rgba(11,13,20,0.72); color:#f8f5ee;", rendered
        )
        self.assertIn(
            ".share-foot { display:flex; justify-content:space-between; gap:8px; "
            "flex-wrap:wrap; overflow-wrap:anywhere; background:rgba(11,13,20,0.72); "
            "color:#f8f5ee;",
            rendered,
        )
        self.assertNotIn(",#7c3aed 100%", rendered)
        self.assertNotIn(",#6366f1)", rendered)
        self.assertNotIn(",#e11d48)", rendered)

        # R3 Low: live-region ARIA on #share-status & execCommand error reporting.
        self.assertIn('id="share-status" role="status" aria-live="polite"', rendered)
        self.assertIn('ok = document.execCommand("copy");', rendered)
        self.assertIn("Copy failed — select text manually.", rendered)

        # R4 Low: #share-copy fallback keeps textarea off-screen and restores focus.
        self.assertIn("const prevFocus = document.activeElement;", rendered)
        self.assertIn("position:fixed;opacity:0;pointer-events:none;", rendered)
        self.assertIn("prevFocus.focus();", rendered)
        self.assertIn('document.getElementById("share-copy").focus();', rendered)

        # R5 Low: #share-status toggles red .is-err styling on failed copy and clears on open/success.
        self.assertIn(".share-status.is-err { color:#f87171; }", rendered)
        self.assertIn('shareStatus.classList.remove("is-err");', rendered)

        # R6 Low: .reveal-card click and keydown handlers no-op outside reveal-mode.
        self.assertEqual(
            rendered.count(
                'if (!document.body.classList.contains("reveal-mode")) return;'
            ),
            2,
        )
        self.assertIn('shareStatus.classList.toggle("is-err", !ok);', rendered)

        # R8 Low: reveal-card has no static tabindex="0"; reveal ARIA is toggled dynamically.
        self.assertNotIn(
            '<article class="card trading reveal-card" tabindex="0"', rendered
        )
        self.assertIn('<article class="card trading reveal-card" data-count=', rendered)
        self.assertIn('card.setAttribute("tabindex", "0");', rendered)
        self.assertIn('card.setAttribute("role", "button");', rendered)
        self.assertIn('card.setAttribute("aria-expanded", "false");', rendered)
        self.assertIn('body.setAttribute("aria-hidden", "true");', rendered)
        self.assertIn('card.removeAttribute("tabindex");', rendered)
        self.assertIn('card.removeAttribute("role");', rendered)
        self.assertIn('card.removeAttribute("aria-expanded");', rendered)
        self.assertIn('body.removeAttribute("aria-hidden");', rendered)
