"""Each baseline exported as its own file, so the read cap bounds it.

An export once embedded every baseline body in `store.json` as escaped JSON text, so a
baseline the import had read within `MAX_READ_BYTES` could still make the sidecar too
large to read back, and every export after it failed. These tests export and restore a
store whose baseline sits exactly at the cap. Every value is invented.
"""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, REGISTRY  # noqa: E402
import _store_export_fixtures as gen  # noqa: E402 - after the bootstrap
import store_export  # noqa: E402 - on sys.path once fixtures is imported
import store_generation  # noqa: E402 - on sys.path once fixtures is imported
import store_import  # noqa: E402 - on sys.path once fixtures is imported
import store_layout  # noqa: E402 - on sys.path once fixtures is imported

#: The invented export time.
WHEN = datetime(2026, 11, 9, 5, 40, tzinfo=timezone.utc)
#: Two invented baseline bodies: the contract's sample, and the same with a trailing space.
BODY = gen.BASELINE_SAMPLE.read_bytes()
OTHER = BODY + b" "


def baseline_generation(
    test: unittest.TestCase, entries: list[object], bodies: tuple[bytes, ...]
) -> Path:
    """A generation holding the sidecar `entries` and a file for each of `bodies`."""
    generation = gen.temp_folder(test) / "gen"
    files = gen.baseline_files(*bodies)
    files[store_layout.SIDECAR_NAME] = gen.sidecar_of([], entries)
    gen.write_layout(generation, files, baselines=len(entries))
    return generation


class BaselineAtTheCapTest(unittest.TestCase):
    """A baseline the import read within the cap exports and restores within it."""

    def test_a_baseline_at_the_read_cap_exports_and_restores(self) -> None:
        body = gen.BASELINE_SAMPLE.read_bytes()
        source = fixtures.temp_store(self)
        store_import.load_baseline(source, body, now=NOW, registry=REGISTRY)
        target = fixtures.temp_store(self)
        # The cap at the body's own length: the largest baseline an import accepts.
        with mock.patch.object(store_generation, "MAX_READ_BYTES", len(body)):
            generation = store_export.write_generation(
                source, gen.temp_folder(self), WHEN
            )
            results = store_import.import_path(
                target, generation, now=NOW + 100, registry=REGISTRY
            )
        self.assertTrue(all(result.ok for result in results))
        before, after = gen.snapshot(source), gen.snapshot(target)
        self.assertEqual(after["baselines"], before["baselines"])


class BaselineFilesRefusedTest(unittest.TestCase):
    """The sidecar's entries and the baseline files must agree one for one, by digest."""

    def test_entries_and_files_that_disagree_refuse_the_generation(self) -> None:
        entry = gen.baseline_entry(BODY, NOW)
        cases: dict[str, tuple[list[object], tuple[bytes, ...]]] = {
            "an entry with no file": ([entry], ()),
            "a file with no entry": ([], (BODY,)),
            "an entry twice": ([entry, entry], (BODY,)),
            "an entry naming another file": ([entry], (OTHER,)),
        }
        for case, (entries, bodies) in cases.items():
            with self.subTest(case=case):
                generation = baseline_generation(self, entries, bodies)
                detail = gen.refused_detail(self, generation)
                self.assertIn(f"the {store_layout.BASELINES_DIR} files", detail)

    def test_a_file_whose_body_is_not_its_name_refuses_the_generation(self) -> None:
        entry = gen.baseline_entry(BODY, NOW)
        generation = baseline_generation(self, [entry], (BODY,))
        name = store_layout.baseline_name(gen.sha(BODY))
        (generation / name).write_bytes(OTHER)  # the manifest then lists OTHER's digest
        manifest = {store_layout.SIDECAR_NAME: gen.sha(gen.sidecar_of([], [entry]))}
        gen.edit_manifest(generation, "files", {**manifest, name: gen.sha(OTHER)})
        self.assertIn(
            f"{name} does not match its name", gen.refused_detail(self, generation)
        )

    def test_a_baseline_name_outside_the_layout_is_refused(self) -> None:
        for name in ("baselines/ABC.json", f"baselines/{'0' * 63}.json", "baselines/x"):
            with self.subTest(name=name):
                generation = gen.one_listen_generation(self)
                files = {store_layout.SIDECAR_NAME: "0" * 64, name: "0" * 64}
                gen.edit_manifest(generation, "files", files)
                detail = gen.refused_detail(self, generation)
                self.assertIn("outside the layout", detail)

    def test_a_version_1_generation_is_refused(self) -> None:
        generation = gen.one_listen_generation(self)
        gen.edit_manifest(generation, "format", "listensmith-export/1")
        self.assertIn(store_layout.EXPORT_FORMAT, gen.refused_detail(self, generation))


class BaselineDecodedOnceTest(unittest.TestCase):
    """A baseline's bytes are parsed once per import, the decoded value passed along."""

    def decodes_of_body(self, path: Path) -> int:
        """Import `path` and count the `decode` calls given the baseline's bytes."""
        with mock.patch.object(
            store_layout, "decode", wraps=store_layout.decode
        ) as decode:
            results = store_import.import_path(
                fixtures.temp_store(self), path, now=NOW, registry=REGISTRY
            )
        self.assertTrue(all(result.ok for result in results))
        return sum(1 for call in decode.call_args_list if call.args == (BODY,))

    def test_a_baseline_file_is_decoded_once(self) -> None:
        path = gen.temp_folder(self) / "baseline.json"
        path.write_bytes(BODY)
        self.assertEqual(self.decodes_of_body(path), 1)

    def test_a_restored_baseline_is_decoded_once(self) -> None:
        entry = gen.baseline_entry(BODY, NOW)
        self.assertEqual(
            self.decodes_of_body(baseline_generation(self, [entry], (BODY,))), 1
        )


if __name__ == "__main__":
    unittest.main()
