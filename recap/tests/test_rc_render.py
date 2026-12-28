"""Tests for rc_render, rc_html, and the recap CLI."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recap  # noqa: E402 - puts recap/src and shared modules on sys.path
import atomic_write  # noqa: E402
import rc_art  # noqa: E402
import rc_html  # noqa: E402
import rc_render  # noqa: E402
import rc_stats  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402
import test_rc_read  # noqa: E402


class RenderAndCliTest(unittest.TestCase):
    def _sample_report(self) -> rc_stats.RecapReport:
        listens = (
            rc_stats.Listen(
                listened_at=int(
                    datetime.datetime(2025, 11, 1, 14, tzinfo=datetime.UTC).timestamp()
                ),
                artist="Returning <Band>",
                track="Old <Song>",
                album="Old LP",
                duration_seconds=180,
                file_path="/m/old/01.mp3",
                catalog_id=None,
                recording_mbid=None,
            ),
            rc_stats.Listen(
                listened_at=int(
                    datetime.datetime(2026, 1, 10, 23, tzinfo=datetime.UTC).timestamp()
                ),
                artist="Returning <Band>",
                track="Anthem & Co",
                album="New LP",
                duration_seconds=240,
                file_path="/m/new/01.mp3",
                catalog_id=None,
                recording_mbid=None,
            ),
            rc_stats.Listen(
                listened_at=int(
                    datetime.datetime(2026, 2, 10, 23, tzinfo=datetime.UTC).timestamp()
                ),
                artist="Fresh Artist",
                track="Discovery",
                album=None,
                duration_seconds=200,
                file_path=None,
                catalog_id=None,
                recording_mbid=None,
            ),
        )
        report = rc_stats.build_recap(
            listens[1:], all_listens=listens, period_label="2026", tz=datetime.UTC
        )
        assert report is not None
        return report

    def test_text_renderer_includes_key_sections(self) -> None:
        text = rc_render.render_text(self._sample_report())
        self.assertIn("# Listensmith Recap — 2026", text)
        self.assertIn("Intro track:", text)
        self.assertIn("Top Artists", text)
        self.assertIn("Monthly Movement", text)
        self.assertIn("Time Machine", text)
        # Single-year albumless report with >= 1h duration exercises remaining render branches.
        solo = rc_stats.build_recap(
            (
                rc_stats.Listen(
                    listened_at=1_768_000_000,
                    artist="Soloist",
                    track="Long Piece",
                    album=None,
                    duration_seconds=4200,
                    file_path=None,
                    catalog_id=None,
                    recording_mbid=None,
                ),
            ),
            period_label="2026",
            tz=datetime.UTC,
        )
        assert solo is not None
        solo_text = rc_render.render_text(solo)
        self.assertIn("1h 10m", solo_text)
        self.assertNotIn("Top Albums", solo_text)
        self.assertNotIn("Time Machine", solo_text)

    def test_json_renderer_is_valid_json_with_expected_fields(self) -> None:
        raw = rc_render.render_json(self._sample_report())
        data = json.loads(raw)
        self.assertEqual(data["period"], "2026")
        self.assertEqual(data["total_listens"], 2)
        self.assertEqual(len(data["top_artists"]), 2)
        self.assertEqual(len(data["yearly_history"]), 2)

    def test_html_renderer_escapes_user_strings_and_has_no_external_urls(self) -> None:
        html = rc_html.render_html(self._sample_report())
        self.assertIn("<!doctype html>", html.lower())
        self.assertIn("Returning &lt;Band&gt;", html)
        self.assertNotIn("Returning <Band>", html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertIn("Reveal Mode", html)
        self.assertIn("Story Mode", html)
        # Multi-month, multi-hour report covers all sparkline and clock color bands.
        rich_listens = (
            rc_stats.Listen(
                int(datetime.datetime(2026, 1, 5, 8, tzinfo=datetime.UTC).timestamp()),
                "Morning Band",
                "Dawn",
                "Sunrise LP",
                210,
                "/m/s/01.mp3",
                None,
                None,
            ),
            rc_stats.Listen(
                int(
                    datetime.datetime(2026, 2, 10, 14, tzinfo=datetime.UTC).timestamp()
                ),
                "Morning Band",
                "Noon",
                "Sunrise LP",
                220,
                "/m/s/02.mp3",
                None,
                None,
            ),
            rc_stats.Listen(
                int(
                    datetime.datetime(2026, 3, 15, 19, tzinfo=datetime.UTC).timestamp()
                ),
                "Evening Band",
                "Dusk",
                "Twilight LP",
                230,
                "/m/t/01.mp3",
                None,
                None,
            ),
            rc_stats.Listen(
                int(
                    datetime.datetime(2026, 4, 20, 23, tzinfo=datetime.UTC).timestamp()
                ),
                "Night Band",
                "Stars",
                "Midnight LP",
                240,
                "/m/n/01.mp3",
                None,
                None,
            ),
        )
        rich = rc_stats.build_recap(rich_listens, period_label="2026", tz=datetime.UTC)
        assert rich is not None
        rich_html = rc_html.render_html(rich)
        self.assertIn("24-Hour Listening Clock", rich_html)
        self.assertIn("<polyline", rich_html)
        self.assertIn("Guess Your #1 Artist", rich_html)
        self.assertIn("Share Summary", rich_html)
        self.assertIn("Metric: Plays", rich_html)

    def test_html_embeds_art_safely_and_handles_single_artist_and_time_rank(
        self,
    ) -> None:
        report = self._sample_report()
        photo_uri = "data:image/jpeg;base64,/9j/4A=="
        cover_uri = "data:image/png;base64,iVBORw0KGgo="

        # Artist photo takes hero-art precedence; covers appear on albums and moments.
        with_photo = rc_html.render_html(
            report,
            art=rc_art.RecapArt(
                artist_photos={"Returning <Band>": photo_uri},
                album_covers={("Returning <Band>", "New LP"): cover_uri},
            ),
        )
        self.assertIn("card-banner has-photo", with_photo)
        self.assertIn(photo_uri, with_photo)
        self.assertIn(cover_uri, with_photo)
        self.assertNotIn("</script></script>", with_photo)

        # Album cover falls back to hero-art when no artist photo is present.
        with_cover_only = rc_html.render_html(
            report,
            art=rc_art.RecapArt(
                artist_photos={},
                album_covers={("Returning <Band>", "New LP"): cover_uri},
            ),
        )
        self.assertIn(f'class="share-art" src="{cover_uri}"', with_cover_only)

        # Single-artist albumless report ranked by time skips trivia and uses fallback footer.
        solo = rc_stats.build_recap(
            (
                rc_stats.Listen(
                    1_768_000_000,
                    "Solo </script> Act",
                    "Piece",
                    None,
                    300,
                    None,
                    None,
                    None,
                ),
            ),
            period_label="2026",
            rank_by="time",
            tz=datetime.UTC,
        )
        assert solo is not None
        solo_html = rc_html.render_html(solo)
        self.assertIn("Metric: Time", solo_html)
        self.assertNotIn("Guess Your #1 Artist", solo_html)
        self.assertIn("\\u003c/script\\u003e", solo_html)
        self.assertIn("Offline Listensmith", solo_html)

    def test_cli_writes_text_json_and_html_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            conn = store_db.open_store(db_path)
            body = json.dumps(
                {
                    "listen_type": "import",
                    "payload": [
                        test_rc_read.make_listen(
                            "Marigold Static", "Harbor Bells", 1_768_000_000
                        ),
                    ],
                }
            ).encode()
            store_ingest.ingest(
                conn, body, now=test_rc_read.NOW, registry=test_rc_read.REGISTRY
            )
            conn.close()

            out_html = Path(tmp) / "recap.html"
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = recap.main(
                    [
                        "--store",
                        str(db_path),
                        "--year",
                        "2026",
                        "--format",
                        "html",
                        "--out",
                        str(out_html),
                    ]
                )
            self.assertEqual(code, 0)
            self.assertTrue(out_html.is_file())
            self.assertIn("Harbor Bells", out_html.read_text(encoding="utf-8"))

            out_json = io.StringIO()
            with contextlib.redirect_stdout(out_json):
                code = recap.main(
                    [
                        "--store",
                        str(db_path),
                        "--format",
                        "json",
                        "--by",
                        "time",
                        "--top",
                        "5",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out_json.getvalue())["total_listens"], 1)

            out_text = io.StringIO()
            with contextlib.redirect_stdout(out_text):
                code = recap.main(
                    [
                        "--store",
                        str(db_path),
                        "--from",
                        "2026-01-01",
                        "--to",
                        "2026-12-31",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertIn("2026-01-01 to 2026-12-31", out_text.getvalue())

    def test_cli_exits_1_when_period_has_no_listens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            conn = store_db.open_store(db_path)
            conn.close()
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = recap.main(["--store", str(db_path), "--year", "2026"])
            self.assertEqual(code, 1)

    def test_cli_refuses_invalid_arguments_with_exit_2(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(recap.main(["--year", "2026", "--from", "2026-01-01"]), 2)
            self.assertEqual(
                recap.main(["--from", "2026-05-01", "--to", "2026-01-01"]), 2
            )
            self.assertEqual(recap.main(["--from", "not-a-date"]), 2)
            self.assertEqual(recap.main(["--top", "0"]), 2)

    def test_cli_exits_2_for_missing_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = recap.main(["--store", str(Path(tmp) / "missing.sqlite3")])
            self.assertEqual(code, 2)

    def test_cli_exits_2_when_out_write_raises_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            conn = store_db.open_store(db_path)
            body = json.dumps(
                {
                    "listen_type": "import",
                    "payload": [
                        test_rc_read.make_listen(
                            "Marigold Static", "Harbor Bells", 1_768_000_000
                        ),
                    ],
                }
            ).encode()
            store_ingest.ingest(
                conn, body, now=test_rc_read.NOW, registry=test_rc_read.REGISTRY
            )
            conn.close()

            err = io.StringIO()
            with (
                mock.patch.object(
                    atomic_write, "replace_text", side_effect=OSError("disk full")
                ),
                contextlib.redirect_stderr(err),
            ):
                code = recap.main(
                    [
                        "--store",
                        str(db_path),
                        "--out",
                        str(Path(tmp) / "out.txt"),
                    ]
                )
            self.assertEqual(code, 2)
            self.assertIn("ERROR: disk full", err.getvalue())

    def test_html_includes_reveal_keyboard_activation_and_zero_slide_guard(
        self,
    ) -> None:
        html = rc_html.render_html(self._sample_report())
        self.assertIn('ev.key === "Enter" || ev.key === " "', html)
        self.assertIn("ev.preventDefault();", html)
        self.assertIn("if (!slides.length) return;", html)

    def test_render_text_shows_sources_and_handles_null_timed_fields(self) -> None:
        ts_mac = int(
            datetime.datetime(2026, 1, 10, 20, tzinfo=datetime.UTC).timestamp()
        )
        ts_win_start = int(
            datetime.datetime(2026, 2, 1, 0, tzinfo=datetime.UTC).timestamp()
        )
        ts_win_end = int(
            datetime.datetime(2026, 2, 5, 12, tzinfo=datetime.UTC).timestamp()
        )
        mixed = rc_stats.build_recap(
            (
                rc_stats.Listen(
                    listened_at=ts_mac,
                    artist="Mac Artist",
                    track="Mac Track",
                    album="Mac LP",
                    duration_seconds=180,
                    file_path=None,
                    catalog_id=None,
                    recording_mbid=None,
                    source="scrobbler",
                    timed=True,
                ),
                rc_stats.Listen(
                    listened_at=None,
                    artist="Pocket Artist",
                    track="Sync Track",
                    album="Pocket LP",
                    duration_seconds=240,
                    file_path=None,
                    catalog_id=None,
                    recording_mbid=None,
                    source="iphone_sync",
                    timed=False,
                    window_start=ts_win_start,
                    window_end=ts_win_end,
                ),
            ),
            period_label="2026",
            tz=datetime.UTC,
        )
        assert mixed is not None
        mixed_text = rc_render.render_text(mixed)
        self.assertIn("## Sources", mixed_text)
        self.assertIn("- **Mac (Apple Music):** 1 plays (3m)", mixed_text)
        self.assertIn("- **iPhone (Finder Sync):** 1 plays (4m)", mixed_text)

        untimed = rc_stats.build_recap(
            (
                rc_stats.Listen(
                    listened_at=None,
                    artist="Pocket Artist",
                    track="Sync Track",
                    album="Pocket LP",
                    duration_seconds=240,
                    file_path=None,
                    catalog_id=None,
                    recording_mbid=None,
                    source="iphone_sync",
                    timed=False,
                    window_start=ts_win_start,
                    window_end=ts_win_end,
                ),
            ),
            period_label="2026",
            tz=datetime.UTC,
        )
        assert untimed is not None
        untimed_text = rc_render.render_text(untimed)
        self.assertIn("## Sources", untimed_text)
        self.assertIn("- **iPhone (Finder Sync):** 1 plays (4m)", untimed_text)
        self.assertNotIn("busiest:", untimed_text)
        self.assertNotIn("Intro track", untimed_text)
        self.assertNotIn("Closing track", untimed_text)
        no_sources = dataclasses.replace(untimed, sources=())
        self.assertNotIn("## Sources", rc_render.render_text(no_sources))

    def test_render_json_includes_sources_and_nulls(self) -> None:
        ts_win_start = int(
            datetime.datetime(2026, 2, 1, 0, tzinfo=datetime.UTC).timestamp()
        )
        ts_win_end = int(
            datetime.datetime(2026, 2, 5, 12, tzinfo=datetime.UTC).timestamp()
        )
        untimed = rc_stats.build_recap(
            (
                rc_stats.Listen(
                    listened_at=None,
                    artist="Pocket Artist",
                    track="Sync Track",
                    album="Pocket LP",
                    duration_seconds=300,
                    file_path=None,
                    catalog_id=None,
                    recording_mbid=None,
                    source="iphone_sync",
                    timed=False,
                    window_start=ts_win_start,
                    window_end=ts_win_end,
                ),
            ),
            period_label="2026",
            tz=datetime.UTC,
        )
        assert untimed is not None
        data = json.loads(rc_render.render_json(untimed))
        self.assertEqual(
            data["sources"],
            [
                {
                    "source": "iphone_sync",
                    "label": "iPhone (Finder Sync)",
                    "listens": 1,
                    "seconds": 300,
                }
            ],
        )
        self.assertIsNone(data["intro_track"])
        self.assertIsNone(data["closing_track"])
        self.assertIsNone(data["busiest_day"])
        self.assertIsNone(data["top_artists"][0]["first_heard_date"])
