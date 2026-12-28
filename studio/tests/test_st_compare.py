"""Unit and router tests for `st_compare_api` (Phase 4 Studio GUI parity)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import st_libs  # noqa: E402, F401 - bootstraps sibling roles and shared libraries
import cmp_card  # noqa: E402
import cmp_types  # noqa: E402
import st_api  # noqa: E402
import st_compare_api  # noqa: E402
import st_server  # noqa: E402


class StudioCompareApiTest(unittest.TestCase):
    """Studio compare endpoints cover taste-card export, Blend match, and SVGs."""

    def _seed_via_upload(self, db_path: Path) -> None:
        sp_bytes = json.dumps(
            [
                {
                    "ts": "2025-03-15T10:00:00Z",
                    "ms_played": 180000,
                    "master_metadata_track_name": "Harbor Lights",
                    "master_metadata_album_artist_name": "Glass Harbor",
                    "master_metadata_album_album_name": "Tidepool",
                }
            ]
        ).encode("utf-8")
        st_api.handle_import_upload(
            db_path, source="spotify", filename="a.json", raw_bytes=sp_bytes
        )

    def test_taste_card_and_match_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            self._seed_via_upload(db_path)

            card_res = st_server.dispatch(
                db_path, method="GET", target="/api/compare/card?label=Me"
            )
            self.assertEqual(card_res.status, 200)
            card_dict = json.loads(card_res.body)
            self.assertEqual(card_dict["total_plays"], 1)

            self.assertEqual(
                st_compare_api.handle_taste_card(db_path, {"top": "0"}).status, 400
            )

            # Match against dict card_json & string card_json
            m1 = st_server.dispatch(
                db_path,
                method="POST",
                target="/api/compare/match",
                body=json.dumps({"card_json": card_dict}).encode("utf-8"),
            )
            self.assertEqual(m1.status, 200)
            self.assertEqual(json.loads(m1.body)["tier"], "Super")

            m2 = st_compare_api.handle_compare_match(
                db_path, {"card_json": json.dumps(card_dict)}
            )
            self.assertEqual(m2.status, 200)

            # Match against mocked Last.fm & ListenBrainz
            fake_card = cmp_types.TasteCard(
                label="friend",
                total_plays=1,
                artists=(cmp_types.CardArtist("Glass Harbor", 1),),
                albums=(),
                tracks=(),
            )
            with mock.patch.object(
                cmp_card, "fetch_lastfm_taste_card", return_value=fake_card
            ):
                self.assertEqual(
                    st_compare_api.handle_compare_match(
                        db_path, {"lastfm_username": "demo", "api_key": "k"}
                    ).status,
                    200,
                )
            with mock.patch.object(
                cmp_card, "fetch_listenbrainz_taste_card", return_value=fake_card
            ):
                self.assertEqual(
                    st_compare_api.handle_compare_match(
                        db_path, {"listenbrainz_username": "demo"}
                    ).status,
                    200,
                )

            # Error cases
            self.assertEqual(
                st_compare_api.handle_compare_match(db_path, {"top": True}).status, 400
            )
            self.assertEqual(
                st_compare_api.handle_compare_match(db_path, {"card_json": 123}).status,
                400,
            )
            self.assertEqual(
                st_compare_api.handle_compare_match(
                    db_path, {"lastfm_username": "demo"}
                ).status,
                400,
            )
            self.assertEqual(
                st_compare_api.handle_compare_match(db_path, {}).status, 400
            )

    def test_visual_svg_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            self._seed_via_upload(db_path)

            col = st_server.dispatch(
                db_path, method="GET", target="/api/compare/collage?grid=3"
            )
            self.assertEqual(col.status, 200)
            self.assertIn("image/svg+xml", col.content_type)
            self.assertIn(b"<svg", col.body)

            rcp = st_server.dispatch(
                db_path, method="GET", target="/api/compare/receipt?top=5"
            )
            self.assertEqual(rcp.status, 200)
            self.assertIn(b"LISTENSMITH RECEIPT", rcp.body)

            self.assertEqual(
                st_server.dispatch(
                    db_path, method="GET", target="/api/compare/unknown"
                ).status,
                404,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path, method="GET", target="/api/compare/collage?grid=7"
                ).status,
                400,
            )
            # Lone-surrogate title returns HTTP 400 instead of UnicodeEncodeError.
            surrogate_status, _, _ = st_compare_api.handle_visual_svg(
                db_path, "collage", {"title": "\ud800"}
            )
            self.assertEqual(surrogate_status, 400)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
