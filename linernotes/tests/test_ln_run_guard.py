"""Tests for ln_run's guards: one bad item never stops a run, and the watch log stays value-free."""

from __future__ import annotations

import contextlib
import io
import os
import sqlite3
import stat
import unittest
from unittest import mock

import _ln_fixtures  # the tripwire, src/ on sys.path, and a temporary home
import ln_artist
import ln_cache
import ln_cover
import ln_names
import ln_overrides
import ln_run
from _ln_cases import NOW, PLAY_1, PLAY_2, SEED, SEED_2, RunCase, catalog_listen
from ln_types import ArtistSeed, Context, Outcome

import run_lock
import store_config
import store_db

#: A message that must never reach the watch log: it stands in for a path or a name.
PRIVATE_TEXT = "invented-folder: Invented Name"


def raise_for(name: str):  # type: ignore[no-untyped-def]  # a test helper
    """A stand-in fetch_artist raising RuntimeError for `name` and settling the rest."""

    def fetch(ctx: Context, seed: ArtistSeed, **kw: bool) -> Outcome:
        if seed.name == name:
            raise RuntimeError(PRIVATE_TEXT)
        key = ln_names.artist_key(seed.name)
        ln_cache.put_artist(ctx.cache, key=key, name=seed.name, state="sure", now=NOW)
        return Outcome(key, seed.name, "sure", "found")

    return fetch


class ItemGuardTest(RunCase):
    def test_a_bug_in_one_artist_fails_it_and_the_next_is_still_fetched(self) -> None:
        self.make_store(
            catalog_listen(PLAY_1, "Marigold Static", "1700000001"),
            catalog_listen(PLAY_2, "Velvet Orchard", "1700000002"),
        )
        held = Outcome("k", "L", "held", "kept")
        with (
            mock.patch.object(
                ln_artist, "fetch_artist", side_effect=raise_for("Marigold Static")
            ),
            mock.patch.object(ln_cover, "fetch_cover", return_value=held),
        ):
            outcomes = ln_run.watch_pass(self.ctx(), out=self.out)
        states = {o.label: (o.state, o.detail) for o in outcomes}
        self.assertEqual(states["Marigold Static"], ("failed", "RuntimeError"))
        self.assertEqual(states["Velvet Orchard"], ("sure", "found"))
        row = ln_cache.artist_row(self.cache, ln_names.artist_key("Marigold Static"))
        assert row is not None
        self.assertEqual(
            (row["state"], row["reason"], row["retry_at"]),
            ("failed", "RuntimeError", NOW + ln_cache.RETRY_FIRST_S),
        )
        self.assertEqual(ln_cache.get_cursor(self.cache), 2)
        self.assertNotIn(PRIVATE_TEXT, self.out.getvalue())

    def test_a_bug_in_one_cover_fails_it_with_its_identity_kept(self) -> None:
        self.make_store(catalog_listen(PLAY_1, "Marigold Static", "1700000001"))
        with (
            mock.patch.object(ln_artist, "fetch_artist", side_effect=raise_for("")),
            mock.patch.object(
                ln_cover, "fetch_cover", side_effect=KeyError(PRIVATE_TEXT)
            ),
        ):
            outcomes = ln_run.watch_pass(self.ctx(), out=self.out)
        (cover,) = [o for o in outcomes if o.key == "catalog-1700000001"]
        self.assertEqual((cover.state, cover.detail), ("failed", "KeyError"))
        row = ln_cache.cover_row(self.cache, "catalog-1700000001")
        assert row is not None
        self.assertEqual(
            (row["state"], row["reason"], row["catalog_id"], row["retry_at"]),
            ("failed", "KeyError", "1700000001", NOW + ln_cache.RETRY_FIRST_S),
        )
        self.assertEqual(ln_cache.get_cursor(self.cache), 1)

    def test_a_due_retry_that_hits_a_bug_is_failed_again(self) -> None:
        ln_cache.mark_cover_failed(
            self.cache, key="catalog-1700000001", reason="x", now=NOW - 2 * 86_400,
            artist="Marigold Static", album="Night Transit", catalog_id="1700000001",
        )  # fmt: skip
        with mock.patch.object(ln_cover, "fetch_cover", side_effect=ValueError):
            outcomes = ln_run.watch_pass(self.ctx(), out=self.out)
        self.assertEqual(
            [(o.state, o.detail) for o in outcomes], [("failed", "ValueError")]
        )

    def test_bulk_fails_the_one_artist_and_goes_on(self) -> None:
        albums = self.home / "Albums"
        albums.mkdir()
        with (
            mock.patch.object(
                ln_run.ln_tags, "seeds_from_folder", return_value=[SEED, SEED_2]
            ),
            mock.patch.object(
                ln_artist, "fetch_artist", side_effect=raise_for(SEED.name)
            ),
        ):
            code = ln_run.bulk(
                self.ctx(), albums, retry_failed=False, out=self.out, err=self.out
            )
        self.assertEqual(code, 1)
        self.assertEqual(
            self.out.getvalue().splitlines(),
            [
                "failed  Marigold Static  RuntimeError",
                "sure  Velvet Orchard  found",
                "1 sure, 0 review, 0 no match, 0 held, 1 failed, 0 skipped",
                "albums: 0 sure, 0 review, 0 no match, 0 failed, 2 skipped",
                "songs: 0 sure, 0 review, 0 no match, 0 failed, 0 skipped",
            ],
        )

    def test_bulk_over_a_folder_it_cannot_list_exits_2_with_one_error_line(
        self,
    ) -> None:
        albums = self.home / "Albums"
        (albums / "Artist").mkdir(parents=True)
        if os.name == "posix":
            albums.chmod(0)
            self.addCleanup(albums.chmod, 0o700)
            block: contextlib.AbstractContextManager[object] = contextlib.nullcontext()
        else:
            block = mock.patch.object(
                ln_run, "_walk", side_effect=PermissionError("denied")
            )
        err = io.StringIO()
        with block, mock.patch.object(ln_artist, "fetch_artist") as fetch:
            code = ln_run.bulk(
                self.ctx(), albums, retry_failed=False, out=self.out, err=err
            )
        self.assertEqual(code, 2)
        fetch.assert_not_called()
        self.assertEqual(
            err.getvalue(),
            f"ERROR: {ln_run.UNLISTABLE_ALBUMS_MESSAGE} (PermissionError)\n",
        )
        lock = run_lock.acquire(self.paths.lock)  # the failed walk let the lock go
        assert lock is not None
        lock.release()

    def test_a_broken_pipe_on_output_is_not_an_unlistable_folder(self) -> None:
        albums = self.home / "Albums"
        albums.mkdir()
        broken = mock.Mock()
        broken.write.side_effect = BrokenPipeError
        err = io.StringIO()
        with (
            mock.patch.object(ln_run.ln_tags, "seeds_from_folder", return_value=[SEED]),
            mock.patch.object(ln_artist, "fetch_artist", side_effect=raise_for("")),
            self.assertRaises(BrokenPipeError),
        ):
            ln_run.bulk(self.ctx(), albums, retry_failed=False, out=broken, err=err)
        self.assertEqual(err.getvalue(), "")

    def test_a_lock_release_error_is_not_an_unlistable_folder(self) -> None:
        albums = self.home / "Albums"
        albums.mkdir()
        lock = mock.MagicMock()
        lock.__exit__.side_effect = OSError
        err = io.StringIO()
        with (
            mock.patch.object(ln_run, "_take_lock", return_value=lock),
            mock.patch.object(ln_run.ln_tags, "seeds_from_folder", return_value=[]),
            self.assertRaises(OSError),
        ):
            ln_run.bulk(self.ctx(), albums, retry_failed=False, out=self.out, err=err)
        self.assertEqual(err.getvalue(), "")

    def test_an_interrupt_is_never_caught(self) -> None:
        self.make_store(catalog_listen(PLAY_1, "Marigold Static", "1700000001"))
        with (
            mock.patch.object(ln_artist, "fetch_artist", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            ln_run.watch_pass(self.ctx(), out=self.out)
        self.assertEqual(ln_cache.get_cursor(self.cache), 0)


class WatchLogTest(RunCase):
    def logged(self, error: Exception) -> str:
        make_ctx = mock.Mock(side_effect=error)
        ln_run.watch_loop(
            make_ctx, out=self.out, sleep=lambda _: None, stop=self.once(),
        )  # fmt: skip
        return self.out.getvalue()

    def once(self):  # type: ignore[no-untyped-def]  # a test helper
        remaining = [1]

        def stop() -> bool:
            remaining[0] -= 1
            return remaining[0] < 0

        return stop

    def test_an_os_or_sqlite_error_is_logged_by_type_alone(self) -> None:
        for error in (
            OSError(PRIVATE_TEXT),
            sqlite3.OperationalError(PRIVATE_TEXT),
            RuntimeError(PRIVATE_TEXT),
        ):
            with self.subTest(error=type(error).__name__):
                self.out.truncate(0)
                self.out.seek(0)
                self.assertEqual(
                    self.logged(error), f"watch pass failed: {type(error).__name__}\n"
                )

    def test_a_config_error_naming_the_home_is_logged_by_type_alone(self) -> None:
        config = self.home / ".config" / "listensmith" / "listensmith.toml"
        error = store_config.ConfigError(f"{config} is not valid TOML")
        logged = self.logged(error)
        self.assertEqual(logged, "watch pass failed: ConfigError\n")
        self.assertNotIn(str(self.home), logged)

    def test_a_value_free_refusal_keeps_its_message(self) -> None:
        for error in (
            ln_overrides.OverrideError('artist "X": must be a table'),
            ln_cache.CacheError("cache schema 9 is newer than this listensmith (1)"),
            store_db.StoreError("store schema 9 is not the one this listensmith reads"),
        ):
            with self.subTest(error=type(error).__name__):
                self.out.truncate(0)
                self.out.seek(0)
                self.assertEqual(
                    self.logged(error),
                    f"watch pass failed: {type(error).__name__}: {error}\n",
                )


class RunLockModeTest(unittest.TestCase):
    def test_the_run_lock_takes_the_stores_one_file_mode(self) -> None:
        path = _ln_fixtures.temp_home(self) / "run.lock"
        with mock.patch.object(store_config, "FILE_MODE", 0o640):
            lock = ln_run._take_lock(path, lambda _seconds: None)
        assert lock is not None
        with lock:
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
