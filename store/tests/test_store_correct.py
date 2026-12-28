"""`store_correct`: correction records, one active per play, each undoable."""

from __future__ import annotations

import copy
import sqlite3
import sys
import unittest
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, PLAY_A, PLAY_B  # noqa: E402
import store_correct  # noqa: E402 - on sys.path once fixtures is imported
import store_ingest  # noqa: E402 - on sys.path once fixtures is imported
from hypothesis import given  # noqa: E402 - after the bootstrap
from hypothesis import strategies as st  # noqa: E402 - after the bootstrap

#: Fixed, invented correction IDs: lowercase uuid4s.
FIX_1 = "3d4e5f60-7182-4d9e-bf0a-2b3c4d5e6f70"
FIX_2 = "4e5f6071-8293-4eaf-8a1b-3c4d5e6f7081"

#: An invented track_metadata, as a held listen carries it.
METADATA: dict[str, object] = {
    "artist_name": "The Paper Lanterns",
    "track_name": "Harbor Lights at Noon",
    "release_name": "Quiet Piers",
    "additional_info": {
        "submission_client": "scrobbler",
        "submission_client_version": "0.1.0",
        "ls_play_id": PLAY_A,
        "duration_ms": 214000,
        "duration_played": 201,
        "ls_genre": "Ambient",
    },
}

#: Keys an amend's objects draw from: every key `check_amend` judges, plus an unknown
#: one, an empty one and one outside ASCII. A fixed set rather than generated text, so
#: Hypothesis spends its time on shapes, not on strings (generating text keys tripped
#: the too_slow health check under machine load).
KEYS = (
    *sorted(store_correct.AMENDABLE_FIELDS),
    *sorted(store_correct.IDENTITY_KEYS),
    *sorted(store_correct.DURATION_KEYS),
    store_correct.INFO_KEY,
    "x",
    "",
    "caf\u00e9",
)
#: Leaf values: each JSON scalar kind, strings again from a fixed set.
LEAVES = (
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**63), max_value=2**63)
    | st.floats()
    | st.sampled_from(("", "Harbor Lights", "\u00e9t\u00e9"))
)

#: Any JSON-like value, the input space `check_amend` must survive, with integer keys
#: kept so the non-string-key refusal is still reached.
AMENDS = st.recursive(
    LEAVES,
    lambda children: (
        st.lists(children, max_size=3)
        | st.dictionaries(
            st.sampled_from(KEYS) | st.integers(min_value=0, max_value=3),
            children,
            max_size=3,
        )
    ),
    max_leaves=10,
)


def held(conn: sqlite3.Connection, *listens: dict[str, object]) -> None:
    """Ingest `listens` as one import body; the test fails if it is refused."""
    result = store_ingest.ingest(
        conn, fixtures.record(*listens), now=NOW, registry=fixtures.REGISTRY
    )
    assert not result.refused, result.findings


def correct(
    conn: sqlite3.Connection,
    *,
    kind: str = "amend",
    amend: Mapping[str, object] | None = None,
    new_id: str = FIX_1,
    now: int = NOW,
    play_id: str = PLAY_A,
) -> store_correct.Correction:
    """Make a correction for `play_id` from the fixture client."""
    return store_correct.make_correction(
        conn,
        client="scrobbler",
        play_id=play_id,
        kind=kind,
        amend=amend,
        now=now,
        new_id=new_id,
        registry=fixtures.REGISTRY,
    )


def stored(conn: sqlite3.Connection) -> int:
    """The number of correction rows."""
    return int(conn.execute("SELECT count(*) FROM corrections").fetchone()[0])


class CheckAmendTests(unittest.TestCase):
    """What an amend may set, refused one rule at a time."""

    def test_refusals(self) -> None:
        cases: list[object] = [
            ["track_name"],
            None,
            "Lantern Rain",
            {},
            {"listened_at": 1793000000},
            {"additional_info": "x"},
            {"additional_info": None},
            {"track_name": float("nan")},
            {"track_name": {1, 2}},
        ]
        cases += [
            {"additional_info": {key: "x"}} for key in store_correct.IDENTITY_KEYS
        ]
        for amend in cases:
            with (
                self.subTest(amend=amend),
                self.assertRaises(store_correct.CorrectionError),
            ):
                store_correct.check_amend(amend)

    def test_each_duration_key_is_refused_at_either_level(self) -> None:
        # Heard time and length are measurements of each piece.
        for key in ("duration", "duration_ms", "duration_played", "duration_played_ms"):
            for amend in ({key: 1000}, {"additional_info": {key: 1000}}):
                with (
                    self.subTest(amend=amend),
                    self.assertRaisesRegex(store_correct.CorrectionError, key),
                ):
                    store_correct.check_amend(amend)

    def test_a_key_that_is_not_a_string_is_refused(self) -> None:
        cases: list[object] = [
            {"additional_info": {1: "x"}},
            {1: "x", "track_name": "Lantern Rain"},
            {"additional_info": {"tags": [{2: "x"}]}},
        ]
        for amend in cases:
            with (
                self.subTest(amend=amend),
                self.assertRaisesRegex(store_correct.CorrectionError, "string"),
            ):
                store_correct.check_amend(amend)

    def test_an_identity_key_is_named_in_the_refusal(self) -> None:
        with self.assertRaisesRegex(store_correct.CorrectionError, "ls_play_id"):
            store_correct.check_amend({"additional_info": {"ls_play_id": PLAY_B}})

    def test_a_good_amend_comes_back_as_a_copy(self) -> None:
        amend: dict[str, object] = {
            "track_name": "Lantern Rain",
            "additional_info": {"ls_genre": "Ambient"},
        }
        checked = store_correct.check_amend(amend)
        self.assertEqual(checked, amend)
        self.assertIsNot(checked["additional_info"], amend["additional_info"])

    @given(amend=AMENDS)
    def test_fuzz_check_amend(self, amend: object) -> None:
        try:
            checked = store_correct.check_amend(amend)
        except store_correct.CorrectionError:
            return
        self.assertLessEqual(set(checked), store_correct.AMENDABLE_FIELDS)
        info = checked.get("additional_info", {})
        assert isinstance(info, dict)
        self.assertFalse(set(info) & store_correct.IDENTITY_KEYS)
        self.assertFalse(set(info) & store_correct.DURATION_KEYS)


class ApplyAmendTests(unittest.TestCase):
    """An amend read over a listen's track_metadata, never written into it."""

    def test_top_level_fields_are_replaced(self) -> None:
        result = store_correct.apply_amend(METADATA, {"track_name": "Lantern Rain"})
        self.assertEqual(result["track_name"], "Lantern Rain")
        self.assertEqual(result["artist_name"], "The Paper Lanterns")

    def test_additional_info_keys_are_merged(self) -> None:
        result = store_correct.apply_amend(
            METADATA, {"additional_info": {"ls_genre": "Drone", "ls_source": "x"}}
        )
        info = result["additional_info"]
        assert isinstance(info, dict)
        self.assertEqual((info["ls_genre"], info["ls_source"]), ("Drone", "x"))
        self.assertEqual(info["ls_play_id"], PLAY_A)

    def test_null_removes_an_optional_key(self) -> None:
        result = store_correct.apply_amend(
            METADATA,
            {"release_name": None, "additional_info": {"ls_genre": None}},
        )
        self.assertNotIn("release_name", result)
        info = result["additional_info"]
        assert isinstance(info, dict)
        self.assertNotIn("ls_genre", info)

    def test_null_for_an_absent_key_is_harmless(self) -> None:
        bare = {"artist_name": "a", "track_name": "b"}
        result = store_correct.apply_amend(bare, {"additional_info": {"x": None}})
        self.assertEqual(result, {**bare, "additional_info": {}})

    def test_the_argument_is_never_mutated(self) -> None:
        before = copy.deepcopy(METADATA)
        amend = {"release_name": None, "additional_info": {"ls_genre": "Drone"}}
        result = store_correct.apply_amend(METADATA, amend)
        self.assertEqual(METADATA, before)
        self.assertIsNot(result["additional_info"], METADATA["additional_info"])

    def test_non_dict_additional_info_raises_value_error(self) -> None:
        for bad in ([1, 2], "bad", None):
            with self.subTest(amend_info=bad), self.assertRaises(ValueError):
                store_correct.apply_amend(METADATA, {"additional_info": bad})
            bad_meta: dict[str, object] = {**METADATA, "additional_info": bad}
            with self.subTest(meta_info=bad), self.assertRaises(ValueError):
                store_correct.apply_amend(
                    bad_meta, {"additional_info": {"ls_genre": "Drone"}}
                )


class MakeCorrectionTests(unittest.TestCase):
    """Making a correction: checked first, then one transaction."""

    def setUp(self) -> None:
        self.conn = fixtures.temp_store(self)
        held(self.conn, fixtures.listen(play_id=PLAY_A))

    def test_an_ignore_is_stored_and_active(self) -> None:
        made = correct(self.conn, kind="ignore")
        self.assertEqual(
            made,
            store_correct.Correction(
                FIX_1, "scrobbler", PLAY_A, "ignore", None, NOW, None
            ),
        )
        active = store_correct.active_corrections(self.conn)
        self.assertEqual(active, {("scrobbler", PLAY_A): made})

    def test_a_new_correction_supersedes_the_active_one(self) -> None:
        first = correct(self.conn, kind="ignore")
        second = correct(
            self.conn, amend={"track_name": "Lantern Rain"}, new_id=FIX_2, now=NOW + 9
        )
        listed = store_correct.list_corrections(self.conn)
        self.assertEqual(
            listed,
            [
                store_correct.Correction(
                    FIX_1, "scrobbler", PLAY_A, "ignore", None, NOW, NOW + 9
                ),
                second,
            ],
        )
        self.assertEqual(first.undone_at, None)
        self.assertEqual(
            store_correct.active_corrections(self.conn), {("scrobbler", PLAY_A): second}
        )
        self.assertEqual(second.amend, {"track_name": "Lantern Rain"})

    def test_an_amend_that_breaks_the_listen_is_refused_and_stores_nothing(
        self,
    ) -> None:
        with self.assertRaises(store_correct.CorrectionError) as caught:
            correct(self.conn, amend={"track_name": ""})
        self.assertIn("payload/0/track_metadata/track_name", str(caught.exception))
        self.assertTrue(caught.exception.findings)
        self.assertEqual(stored(self.conn), 0)

    def test_a_refused_amend_leaves_the_active_correction_alone(self) -> None:
        first = correct(self.conn, kind="ignore")
        with self.assertRaises(store_correct.CorrectionError):
            correct(self.conn, amend={"artist_name": 7}, new_id=FIX_2)
        self.assertEqual(store_correct.list_corrections(self.conn), [first])

    def test_a_refusal_names_the_path_never_the_finding_message(self) -> None:
        with self.assertRaises(store_correct.CorrectionError) as caught:
            correct(self.conn, amend={"artist_name": 7})
        message = caught.exception.findings[0].message
        self.assertNotIn(message, str(caught.exception))
        self.assertIn("artist_name", str(caught.exception))

    def test_an_amend_is_checked_against_every_piece(self) -> None:
        conn = fixtures.temp_store(self)
        # Only piece 1 carries a catalog ID, which a catalog source requires.
        first = fixtures.listen(play_id=PLAY_B, ls_catalog_id="cat-0001")
        second = fixtures.listen(play_id=PLAY_B, piece=2, listened_at=1793003600)
        held(conn, first, second)
        amend = {"additional_info": {"ls_source": "catalog"}}
        with self.assertRaisesRegex(store_correct.CorrectionError, "piece 2"):
            correct(conn, amend=amend, play_id=PLAY_B)
        self.assertEqual(stored(conn), 0)

    def test_an_unknown_play_is_refused(self) -> None:
        with self.assertRaises(store_correct.CorrectionError) as caught:
            correct(self.conn, kind="ignore", play_id=PLAY_B)
        self.assertEqual(
            str(caught.exception), f"no listen held for scrobbler {PLAY_B}"
        )
        self.assertEqual(stored(self.conn), 0)

    def test_a_bad_kind_or_shape_is_refused(self) -> None:
        cases: list[tuple[str, Mapping[str, object] | None]] = [
            ("delete", None),
            ("ignore", {"track_name": "Lantern Rain"}),
            ("amend", None),
        ]
        for kind, amend in cases:
            with (
                self.subTest(kind=kind),
                self.assertRaises(store_correct.CorrectionError),
            ):
                correct(self.conn, kind=kind, amend=amend)
        self.assertEqual(stored(self.conn), 0)

    def test_a_bad_or_used_id_is_refused(self) -> None:
        correct(self.conn, kind="ignore")
        for new_id in (FIX_2.upper(), "not-a-uuid", FIX_1):
            with (
                self.subTest(new_id=new_id),
                self.assertRaises(store_correct.CorrectionError),
            ):
                correct(self.conn, kind="ignore", new_id=new_id)
        self.assertEqual(stored(self.conn), 1)


class UndoCorrectionTests(unittest.TestCase):
    """Undoing a correction restores the original."""

    def setUp(self) -> None:
        self.conn = fixtures.temp_store(self)
        held(self.conn, fixtures.listen(play_id=PLAY_A))

    def test_undo_stamps_and_deactivates(self) -> None:
        correct(self.conn, kind="ignore")
        undone = store_correct.undo_correction(self.conn, FIX_1, now=NOW + 3)
        self.assertEqual(undone.undone_at, NOW + 3)
        self.assertEqual(store_correct.active_corrections(self.conn), {})
        self.assertEqual(store_correct.list_corrections(self.conn), [undone])

    def test_an_unknown_id_is_refused(self) -> None:
        with self.assertRaisesRegex(store_correct.CorrectionError, FIX_2):
            store_correct.undo_correction(self.conn, FIX_2, now=NOW)

    def test_an_undone_correction_cannot_be_undone_again(self) -> None:
        correct(self.conn, kind="ignore")
        store_correct.undo_correction(self.conn, FIX_1, now=NOW + 3)
        with self.assertRaisesRegex(store_correct.CorrectionError, "already undone"):
            store_correct.undo_correction(self.conn, FIX_1, now=NOW + 4)
        self.assertEqual(
            store_correct.list_corrections(self.conn)[0].undone_at, NOW + 3
        )

    def test_correction_of_rejects_non_object_or_invalid_amend_json(self) -> None:
        bad_amends = (
            "[1,2]",
            "42",
            "{not-json",
            '{"additional_info": [1, 2]}',
            '{"additional_info": null}',
            '{"additional_info": "bad"}',
        )
        for bad_amend in bad_amends:
            row = (FIX_1, "scrobbler", PLAY_A, "amend", bad_amend, NOW, None)
            with self.subTest(amend=bad_amend), self.assertRaises(ValueError):
                store_correct.correction_of(row)
        good_row = (
            FIX_1,
            "scrobbler",
            PLAY_A,
            "amend",
            '{"additional_info": {"ls_genre": "Ambient"}}',
            NOW,
            None,
        )
        parsed = store_correct.correction_of(good_row)
        self.assertEqual(parsed.amend, {"additional_info": {"ls_genre": "Ambient"}})


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
