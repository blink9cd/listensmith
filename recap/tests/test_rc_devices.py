"""Tests for recap device breakdown and streaming adapter source labels."""

from __future__ import annotations

import dataclasses
import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recap  # noqa: E402, F401 - puts recap/src and shared modules on sys.path
import rc_html  # noqa: E402
import rc_read  # noqa: E402
import rc_render  # noqa: E402
import rc_stats  # noqa: E402
import store_db  # noqa: E402
import store_import  # noqa: E402
import store_ingest  # noqa: E402
import test_rc_read  # noqa: E402


def _make_device_listen(
    artist: str,
    track: str,
    at: int,
    *,
    client: str = "scrobbler",
    duration: int = 200,
    device: str | None = None,
    device_type: str | None = None,
) -> dict[str, object]:
    """Build one contract-valid listen record with optional device fields."""
    entry = test_rc_read.make_listen(artist, track, at, duration=duration)
    meta = entry["track_metadata"]
    assert isinstance(meta, dict)
    info = meta["additional_info"]
    assert isinstance(info, dict)
    info["submission_client"] = client
    if device is not None:
        info["ls_device"] = device
    if device_type is not None:
        info["ls_device_type"] = device_type
    return entry


class RecapDevicesTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "listens.sqlite3"
        self.conn = store_db.open_store(self.db_path)
        self.addCleanup(self.conn.close)

    def _ingest(self, *entries: dict[str, object]) -> None:
        body = json.dumps({"listen_type": "import", "payload": list(entries)}).encode()
        result = store_ingest.ingest(
            self.conn, body, now=test_rc_read.NOW, registry=test_rc_read.REGISTRY
        )
        self.assertEqual(result.findings, (), result.findings)

    def test_legacy_store_without_device_metadata_omits_devices(self) -> None:
        ts = int(datetime.datetime(2026, 3, 1, 12, tzinfo=datetime.UTC).timestamp())
        self._ingest(
            _make_device_listen("Ghost Choir", "Track A", ts),
            _make_device_listen("Ghost Choir", "Track B", ts + 300),
        )
        rows = rc_read.read_listens(self.db_path)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r.device is None and r.device_type is None for r in rows))

        report = rc_stats.build_recap(rows, period_label="2026", tz=datetime.UTC)
        assert report is not None
        self.assertEqual(report.devices, ())
        self.assertNotIn("## Devices", rc_render.render_text(report))
        self.assertNotIn("<h2>Devices</h2>", rc_html.render_html(report))
        self.assertEqual(json.loads(rc_render.render_json(report))["devices"], [])

    def test_mixed_store_reads_devices_tags_iphone_sync_and_groups_unspecified(
        self,
    ) -> None:
        t0 = int(datetime.datetime(2026, 4, 1, 10, tzinfo=datetime.UTC).timestamp())
        t1 = t0 + 1000
        self._ingest(
            _make_device_listen(
                "Band One",
                "Win Song",
                t0 + 100,
                client="listensmith-windows",
                duration=240,
                device="gaming-pc",
                device_type="desktop",
            ),
            _make_device_listen(
                "Band One",
                "Win Song 2",
                t0 + 200,
                client="listensmith-windows",
                duration=180,
                device="gaming-pc",
                device_type="desktop",
            ),
            _make_device_listen(
                "Band Two",
                "Spot Song",
                t0 + 300,
                client="listensmith-spotify",
                duration=210,
                device_type="laptop",
            ),
            _make_device_listen(
                "Band Three",
                "Ytm Song",
                t0 + 400,
                client="listensmith-ytm",
                duration=190,
                device="living-room",
            ),
            _make_device_listen(
                "Band Four",
                "Untagged Mac",
                t0 + 500,
                client="scrobbler",
                duration=200,
            ),
        )
        for captured_at, play_count, last_played in (
            (t0, 2, None),
            (t1, 3, t0 + 600),
        ):
            track: dict[str, object] = {
                "artist_name": "Pocket Band",
                "track_name": "Commute Song",
                "release_name": "Commute LP",
                "duration_ms": 220_000,
                "play_count": play_count,
                "ls_persistent_id": "CCCC1111DDDD2222",
                "ls_file_path": "/music/Pocket/01.mp3",
            }
            if last_played is not None:
                track["last_played_at"] = last_played
            doc = {
                "baseline_type": "play_counts",
                "captured_at": captured_at,
                "submission_client": "music-baseline",
                "submission_client_version": "0.1.0",
                "tracks": [track],
            }
            status = store_import.load_baseline(
                self.conn,
                json.dumps(doc).encode("utf-8"),
                now=test_rc_read.NOW,
                registry=test_rc_read.REGISTRY,
            )
            self.assertEqual(status, store_import.LOADED)

        rows = rc_read.read_listens(self.db_path)
        self.assertEqual(len(rows), 6)
        iphone_rows = [r for r in rows if r.source == "iphone_sync"]
        self.assertEqual(len(iphone_rows), 1)
        self.assertIsNone(iphone_rows[0].device)
        self.assertEqual(iphone_rows[0].device_type, "phone")

        report = rc_stats.build_recap(rows, period_label="2026", tz=datetime.UTC)
        assert report is not None
        self.assertEqual(
            sum(d.listens for d in report.devices),
            report.total_listens,
        )
        self.assertEqual(
            [(d.device_type, d.device, d.label, d.listens) for d in report.devices],
            [
                ("desktop", "gaming-pc", "gaming-pc (Desktop)", 2),
                ("phone", None, "Phone", 1),
                ("laptop", None, "Laptop", 1),
                (None, None, "Unspecified", 1),
                (None, "living-room", "living-room", 1),
            ],
        )

    def test_source_label_maps_streaming_and_windows_adapters(self) -> None:
        self.assertEqual(rc_stats.source_label("listensmith-spotify"), "Spotify")
        self.assertEqual(rc_stats.source_label("listensmith-ytm"), "YouTube Music")
        self.assertEqual(rc_stats.source_label("listensmith-windows"), "Windows")
        self.assertEqual(rc_stats.source_label("scrobbler"), "Mac (Apple Music)")
        self.assertEqual(rc_stats.source_label("iphone_sync"), "iPhone (Finder Sync)")
        self.assertEqual(rc_stats.source_label("custom-source"), "custom-source")

    def test_renderers_emit_devices_and_escape_html(self) -> None:
        ts = int(datetime.datetime(2026, 5, 10, 18, tzinfo=datetime.UTC).timestamp())
        listens = (
            rc_stats.Listen(
                listened_at=ts,
                artist="Signal Band",
                track="Desk Track",
                album="Desk LP",
                duration_seconds=300,
                file_path=None,
                catalog_id=None,
                recording_mbid=None,
                source="listensmith-windows",
                device="studio <pc> & dac",
                device_type="desktop",
            ),
            rc_stats.Listen(
                listened_at=ts + 400,
                artist="Signal Band",
                track="Untagged Track",
                album="Desk LP",
                duration_seconds=180,
                file_path=None,
                catalog_id=None,
                recording_mbid=None,
                source="listensmith-spotify",
            ),
        )
        report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
        assert report is not None

        data = json.loads(rc_render.render_json(report))
        self.assertEqual(
            data["devices"],
            [
                {
                    "device_type": "desktop",
                    "device": "studio <pc> & dac",
                    "label": "studio <pc> & dac (Desktop)",
                    "listens": 1,
                    "seconds": 300,
                },
                {
                    "device_type": None,
                    "device": None,
                    "label": "Unspecified",
                    "listens": 1,
                    "seconds": 180,
                },
            ],
        )

        text_out = rc_render.render_text(report)
        self.assertIn("## Devices", text_out)
        self.assertIn("- **studio <pc> & dac (Desktop):** 1 plays (5m)", text_out)
        self.assertIn("- **Unspecified:** 1 plays (3m)", text_out)

        html_out = rc_html.render_html(report)
        self.assertIn("<h2>Sources</h2>", html_out)
        self.assertIn("<h2>Devices</h2>", html_out)
        self.assertIn("studio &lt;pc&gt; &amp; dac (Desktop)", html_out)
        self.assertNotIn("studio <pc> & dac (Desktop)", html_out)
        self.assertIn("Unspecified", html_out)

        devices_only = dataclasses.replace(report, sources=())
        devices_only_html = rc_html.render_html(devices_only)
        self.assertNotIn("<h2>Sources</h2>", devices_only_html)
        self.assertIn("<h2>Devices</h2>", devices_only_html)
