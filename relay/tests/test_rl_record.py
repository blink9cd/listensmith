"""Tests for rl_record: a submission body into a NowRecord, or the findings refusing it."""

from __future__ import annotations

import json
import unittest

import _relay_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _rl_fixtures
import rl_record
from hypothesis import given, settings
from hypothesis import strategies as st
from rl_types import PlayerKey

CONTRACT_SAMPLES = _rl_fixtures.CONTRACT_SAMPLES


def sample(name: str) -> dict[str, object]:
    """A contract sample record, parsed."""
    path = CONTRACT_SAMPLES / "valid" / f"{name}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def info_of(document: dict[str, object]) -> dict[str, object]:
    """The first payload entry's additional_info, for editing in place."""
    payload = document["payload"]
    assert isinstance(payload, list)
    info = payload[0]["track_metadata"]["additional_info"]
    assert isinstance(info, dict)
    return info


def body(document: dict[str, object]) -> bytes:
    """A record as the bytes a client posts."""
    return json.dumps(document).encode("utf-8")


class ParseBodyTest(unittest.TestCase):
    def test_playing_now_sample_parses(self) -> None:
        body = (CONTRACT_SAMPLES / "valid" / "playing-now-local-file.json").read_bytes()
        record, findings = rl_record.parse_body(body)
        self.assertEqual(findings, [])
        assert record is not None
        self.assertEqual(record.player, PlayerKey("scrobbler", ""))
        self.assertEqual(
            (record.state, record.position_s, record.rate), ("playing", 42.5, 1.0)
        )

    def test_every_field_of_the_local_file_sample(self) -> None:
        raw = (CONTRACT_SAMPLES / "valid" / "playing-now-local-file.json").read_bytes()
        record, _ = rl_record.parse_body(raw)
        self.assertEqual(record, _rl_fixtures.now_record())

    def test_the_podcast_sample_keeps_its_player_rate_and_media_type(self) -> None:
        record, findings = rl_record.parse_body(
            body(sample("playing-now-podcast-at-rate"))
        )
        self.assertEqual(findings, [])
        assert record is not None
        self.assertEqual(record.player, PlayerKey("scrobbler", "Music"))
        self.assertEqual((record.state, record.rate), ("paused", 1.5))
        self.assertEqual((record.media_type, record.album), ("podcast", None))
        self.assertEqual(record.position_s, 600.0)
        self.assertIsInstance(record.position_s, float)
        self.assertEqual(record.duration_s, 2400.0)

    def test_duration_in_seconds_and_a_catalog_stream(self) -> None:
        document = sample("playing-now-local-file")
        info = info_of(document)
        del info["duration_ms"], info["ls_file_path"], info["ls_play_id"]
        info["duration"] = 214
        info["ls_source"] = "catalog"
        info["ls_catalog_id"] = "1440000001"
        record, findings = rl_record.parse_body(body(document))
        self.assertEqual(findings, [])
        assert record is not None
        self.assertEqual(record.duration_s, 214.0)
        self.assertEqual((record.catalog_id, record.file_path), ("1440000001", None))
        self.assertIsNone(record.play_id)
        self.assertIsNone(record.catalog_provider)
        self.assertIsNone(record.artwork_url)

    def test_catalog_provider_and_artwork_url_are_read(self) -> None:
        document = sample("playing-now-local-file")
        info = info_of(document)
        del info["ls_file_path"]
        info["ls_source"] = "catalog"
        info["ls_catalog_id"] = "4cOdK2wGLETKBW3PvgPWqT"
        info["ls_catalog_provider"] = "spotify"
        info["ls_artwork_url"] = "https://i.scdn.co/image/cover-sample"
        record, findings = rl_record.parse_body(body(document))
        self.assertEqual(findings, [])
        assert record is not None
        self.assertEqual(record.catalog_provider, "spotify")
        self.assertEqual(record.artwork_url, "https://i.scdn.co/image/cover-sample")

    def test_no_duration_and_no_media_type(self) -> None:
        document = sample("playing-now-local-file")
        info = info_of(document)
        del info["duration_ms"], info["ls_media_type"]
        record, findings = rl_record.parse_body(body(document))
        self.assertEqual(findings, [])
        assert record is not None
        self.assertIsNone(record.duration_s)
        self.assertEqual(record.media_type, "music")

    def test_the_year_and_favorited_flag_are_read(self) -> None:
        document = sample("playing-now-local-file")
        info = info_of(document)
        info["ls_year"] = 2021
        info["ls_music_favorited"] = True
        record, findings = rl_record.parse_body(body(document))
        self.assertEqual(findings, [])
        assert record is not None
        self.assertEqual((record.year, record.favorited), (2021, True))

    def test_a_year_sent_as_a_whole_float_is_read_as_an_int(self) -> None:
        # JSON Schema's "integer" accepts 2021.0, which json.loads reads as a float.
        document = sample("playing-now-local-file")
        info_of(document)["ls_year"] = 2021.0
        record, findings = rl_record.parse_body(body(document))
        self.assertEqual(findings, [])
        assert record is not None
        self.assertIs(type(record.year), int)
        self.assertEqual(record.year, 2021)

    def test_a_false_favorited_flag_is_kept_as_false(self) -> None:
        document = sample("playing-now-local-file")
        info_of(document)["ls_music_favorited"] = False
        record, findings = rl_record.parse_body(body(document))
        self.assertEqual(findings, [])
        assert record is not None
        self.assertIs(record.favorited, False)
        self.assertIsNone(record.year)

    def test_no_year_and_no_favorited_flag_read_as_none(self) -> None:
        document = sample("playing-now-local-file")
        info = info_of(document)
        self.assertNotIn("ls_year", info)
        self.assertNotIn("ls_music_favorited", info)
        record, findings = rl_record.parse_body(body(document))
        self.assertEqual(findings, [])
        assert record is not None
        self.assertIsNone(record.year)
        self.assertIsNone(record.favorited)

    def test_a_single_is_refused(self) -> None:
        raw = (CONTRACT_SAMPLES / "valid" / "single-local-file.json").read_bytes()
        self.assertEqual(rl_record.parse_body(raw), (None, ["listens go to the store"]))

    def test_invalid_json_is_a_finding(self) -> None:
        record, findings = rl_record.parse_body(b"{not json")
        self.assertIsNone(record)
        self.assertEqual(findings, [rl_record.NOT_JSON])

    def test_nan_and_infinity_are_refused_as_the_store_refuses_them(self) -> None:
        for field in ("ls_position_seconds", "ls_rate", "ls_measured_at"):
            for constant in ("NaN", "Infinity", "-Infinity"):
                with self.subTest(field=field, constant=constant):
                    document = sample("playing-now-local-file")
                    info_of(document)[field] = 1.0
                    text = body(document).decode("utf-8")
                    edited = text.replace(f'"{field}": 1.0', f'"{field}": {constant}')
                    self.assertNotEqual(edited, text)
                    self.assertEqual(
                        rl_record.parse_body(edited.encode("utf-8")),
                        (None, [rl_record.NOT_JSON]),
                    )

    def test_a_body_that_is_not_utf8_is_a_finding(self) -> None:
        self.assertEqual(
            rl_record.parse_body(b"\xff\xfe"), (None, [rl_record.NOT_JSON])
        )

    def test_a_contract_failure_is_its_findings(self) -> None:
        raw = (CONTRACT_SAMPLES / "invalid" / "playing-now-bad-state.json").read_bytes()
        record, findings = rl_record.parse_body(raw)
        self.assertIsNone(record)
        self.assertTrue(findings)
        self.assertTrue(all(": " in finding for finding in findings), findings)
        self.assertTrue(any("ls_state" in finding for finding in findings))

    def test_a_json_array_is_a_contract_finding(self) -> None:
        record, findings = rl_record.parse_body(b"[]")
        self.assertIsNone(record)
        self.assertEqual(len(findings), 1)
        self.assertIn("listen_type", findings[0])


class ParseBodyPropertyTest(unittest.TestCase):
    @settings(max_examples=60, deadline=None)
    @given(st.binary(max_size=256))
    def test_fuzz_parse_body(self, raw: bytes) -> None:
        record, findings = rl_record.parse_body(raw)
        # Exactly one of the two: a record, or the reasons there is none.
        self.assertNotEqual(record is None, findings == [])
        self.assertTrue(all(isinstance(finding, str) for finding in findings))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
