"""`store_generation`: a generation is checked whole, and each broken one is refused."""

from __future__ import annotations

import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, PLAY_A, PLAY_B  # noqa: E402
import _store_export_fixtures as gen  # noqa: E402 - after the bootstrap
import store_generation  # noqa: E402 - on sys.path once fixtures is imported
import store_import  # noqa: E402 - on sys.path once fixtures is imported
import store_layout  # noqa: E402 - on sys.path once fixtures is imported
from hypothesis import HealthCheck, given, settings  # noqa: E402 - after the bootstrap
from hypothesis import strategies as st  # noqa: E402 - after the bootstrap

# A registered profile loaded at import, before the first `@given`: derandomize=True keeps
# the in-suite run reproducible, deadline=None keeps a loaded machine from reading as a
# flaky property, and too_slow is suppressed because a cold cache's first text draw pays a
# one-time setup.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

#: Amends a sidecar may not hold: a duration and an identity key.
DURATION = {"additional_info": {"duration_ms": 1}}
IDENTITY = {"additional_info": {"ls_play_id": PLAY_B}}
#: The first listens file of a generation.
FIRST = f"{store_layout.LISTENS_DIR}/{store_layout.LISTEN_FILE_FORMAT.format(1)}"


class RefusedGenerationTest(unittest.TestCase):
    """Each broken manifest or sidecar refuses the whole generation, storing nothing."""

    def test_one_flipped_byte_refuses_the_whole_generation(self) -> None:
        generation = gen.write_generation(gen.populated(self), gen.temp_folder(self))
        data = bytearray((generation / FIRST).read_bytes())
        data[10] ^= 1
        (generation / FIRST).write_bytes(bytes(data))
        target = fixtures.temp_store(self)
        [result] = gen.restore(target, generation)
        self.assertEqual(
            (result.path, result.kind, result.ok), (generation, "generation", False)
        )
        self.assertIn(FIRST, result.detail)
        self.assertTrue(gen.is_empty(target))

    def test_each_broken_manifest_key_is_refused(self) -> None:
        cases: list[tuple[str, object]] = [
            ("files", []),
            ("submissions", -1),
            ("created_at", "noon"),
            ("files", {"store.json": "XYZ"}),
            ("files", {"listens/00000001.json": "0" * 64}),
            ("submissions", 7),
            ("corrections", 7),
            ("baselines", 7),
        ]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                generation = gen.one_listen_generation(self)
                gen.edit_manifest(generation, key, value)
                gen.refused_detail(self, generation)

    def test_a_name_outside_the_layout_is_refused(self) -> None:
        names = ["../x.json", "listens/../store.json", "/listens/x.json", "other.json"]
        for name in [
            *names,
            "listens/..",
            "listens/a/b.json",
            "listens//x.json",
            "listens/\ud800",
            "listens/\0",
            "listens/abc.json",
            "listens/1.json",
        ]:
            with self.subTest(name=name):
                generation = gen.one_listen_generation(self)
                files = {store_layout.SIDECAR_NAME: "0" * 64, name: "0" * 64}
                gen.edit_manifest(generation, "files", files)
                self.assertIn(
                    "outside the layout", gen.refused_detail(self, generation)
                )

    def test_an_unreadable_or_unparsable_manifest_is_refused(self) -> None:
        generation = gen.one_listen_generation(self)
        (generation / store_layout.MANIFEST_NAME).write_bytes(b"\xff")
        gen.refused_detail(self, generation)
        (generation / store_layout.MANIFEST_NAME).unlink()
        self.assertIn(store_layout.MANIFEST_NAME, gen.refused_detail(self, generation))

    def test_a_listed_file_missing_or_an_unlisted_file_present_is_refused(self) -> None:
        generation = gen.one_listen_generation(self)
        (generation / "listens" / "00000009.json").write_bytes(b"{}")
        self.assertIn("listens/00000009.json", gen.refused_detail(self, generation))
        (generation / "listens" / "00000009.json").unlink()
        (generation / "listens" / "00000001.json").unlink()
        self.assertIn("listens/00000001.json", gen.refused_detail(self, generation))

    def test_each_broken_sidecar_is_refused(self) -> None:
        broken = [
            json.dumps({"format": "other"}).encode(),
            json.dumps({"format": store_layout.SIDECAR_FORMAT}).encode(),
            gen.sidecar_of([7], []),
            gen.sidecar_of([{**gen.CORRECTION, "kind": "erase"}], []),
            gen.sidecar_of([{**gen.CORRECTION, "made_at": 2**63}], []),
            gen.sidecar_of([{**gen.CORRECTION, "id": "not-a-uuid"}], []),
            gen.sidecar_of([{**gen.CORRECTION, "play_id": 7}], []),
            gen.sidecar_of([{**gen.CORRECTION, "play_id": "\ud800"}], []),
            gen.broken_correction(undone_at=NOW - 1),
            gen.broken_correction(amend={"track_name": "Invented"}),
            gen.broken_correction(kind="amend"),
            gen.broken_correction(kind="amend", amend={"bogus": 1}),
            gen.broken_correction(kind="amend", amend=DURATION),
            gen.broken_correction(kind="amend", amend=IDENTITY),
            gen.sidecar_of([], [7]),
            gen.sidecar_of([], [{**gen.BASELINE, "captured_at": "noon"}]),
            gen.sidecar_of([], [{**gen.BASELINE, "loaded_at": True}]),
            gen.sidecar_of([], [{**gen.BASELINE, "sha256": "ABC"}]),
            b"\xff",
        ]
        for data in broken:
            with self.subTest(sidecar=data):
                generation = gen.temp_folder(self) / "gen"
                gen.write_layout(generation, {store_layout.SIDECAR_NAME: data})
                detail = gen.refused_detail(self, generation)
                self.assertIn(store_layout.SIDECAR_NAME, detail)
                for value in ("Invented", "bogus", "duration_ms", "ls_play_id"):
                    self.assertNotIn(value, detail)  # no value in a refusal

    def test_a_linked_member_or_listens_folder_is_refused(self) -> None:
        for linked in (FIRST, store_layout.LISTENS_DIR):
            with self.subTest(linked=linked):
                generation = gen.one_listen_generation(self)
                outside = gen.temp_folder(self) / "outside"
                (generation / linked).rename(outside)
                (generation / linked).symlink_to(outside)
                gen.refused_detail(self, generation)

    def test_a_fifo_or_an_oversized_member_is_refused_unread(self) -> None:
        generation = gen.temp_folder(self) / "gen"
        padded = fixtures.record(fixtures.listen(play_id=PLAY_A)) + b" " * 4096
        files = {FIRST: padded, store_layout.SIDECAR_NAME: gen.sidecar_of([], [])}
        gen.write_layout(generation, files)
        manifest = (generation / store_layout.MANIFEST_NAME).stat().st_size
        with mock.patch.object(store_generation, "MAX_READ_BYTES", manifest):
            self.assertIn(FIRST, gen.refused_detail(self, generation))
        (generation / FIRST).unlink()
        gen.make_fifo(self, generation / FIRST)  # read, it would block the restore
        self.assertIn(FIRST, gen.refused_detail(self, generation))

    def test_a_fifo_manifest_makes_a_plain_folder(self) -> None:
        folder = gen.temp_folder(self)
        gen.make_fifo(self, folder / store_layout.MANIFEST_NAME)
        [result] = gen.import_bounded(self, folder)
        self.assertEqual(result.detail, store_import.SKIPPED_SPECIAL)

    def test_a_folder_with_another_manifest_is_imported_as_files(self) -> None:
        generation = gen.one_listen_generation(self)
        gen.edit_manifest(generation, "format", "other-export/9")
        conn = fixtures.temp_store(self)
        kinds = {r.path.name: r.kind for r in gen.import_all(conn, generation)}
        expected = {"listens": "unknown", "manifest.json": "unknown"}
        self.assertEqual(kinds, {**expected, "store.json": "unknown"})
        shutil.rmtree(generation / "listens")
        (generation / store_layout.MANIFEST_NAME).write_bytes(b"\xff")
        self.assertEqual(len(gen.import_all(conn, generation)), 2)

    @settings(max_examples=150, deadline=None)
    @given(
        value=gen.JSON_VALUES
        | st.fixed_dictionaries(
            {"format": st.just(store_layout.EXPORT_FORMAT), "files": gen.JSON_VALUES}
        )
    )
    def test_fuzz_parse_manifest(self, value: object) -> None:
        try:
            store_layout.parse_manifest(json.dumps(value).encode())
        except store_layout.GenerationRefused:
            pass  # a refusal is an expected outcome; any other exception fails

    @settings(max_examples=150, deadline=None)
    @given(
        value=gen.JSON_VALUES
        | st.fixed_dictionaries(
            {
                "format": st.just(store_layout.SIDECAR_FORMAT),
                "corrections": st.lists(gen.JSON_VALUES, max_size=2),
                "baselines": st.lists(gen.JSON_VALUES, max_size=2),
            }
        )
    )
    def test_fuzz_parse_sidecar(self, value: object) -> None:
        try:
            store_layout.parse_sidecar(json.dumps(value).encode())
        except store_layout.GenerationRefused:
            pass  # a refusal is an expected outcome; any other exception fails


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
