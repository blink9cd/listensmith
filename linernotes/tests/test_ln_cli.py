"""Tests for linernotes' command line: the parser, and each data command through `main`.

Every command runs through `linernotes.main` with a fake `Host` on a temporary home, so no
test reaches the real HOME, launchd or the network. The admin commands (status, install,
uninstall) are in `test_ln_cli_admin.py`, and `override` and `show` in `test_ln_cli_owner.py`.
"""

from __future__ import annotations

import contextlib
import io
import json
import shlex
import sqlite3
import sys
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_cache
import ln_musicbrainz
import ln_names
import ln_paths
import ln_run
from _ln_fixtures import MBID_1, MBID_2, MBID_3
from _ln_host_fixtures import NOW_EPOCH, Kit
from ln_types import Candidate, Verdict
from mutagen.id3 import ID3, TALB, TPE1, TXXX

import store_db

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import linernotes  # noqa: E402 - the entry point, one folder up

PROG = "listensmith linernotes"
ARTIST = "Velvet Orchard"
JPEG = b"\xff\xd8\xff" + b"invented"
NO_RELATIONS = json.dumps({"relations": []}).encode()


def relation_url(mbid: str) -> str:
    return f"{ln_musicbrainz.BASE}/artist/{mbid}?inc=url-rels&fmt=json"


def write_track(path: Path, artist: str, album: str, mbid: str | None) -> None:
    """An empty file at `path` carrying ID3 tags only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    frames = ID3()
    frames.add(TPE1(encoding=3, text=[artist]))
    frames.add(TALB(encoding=3, text=[album]))
    if mbid:
        frames.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[mbid]))
    frames.save(path)


class CliCase(unittest.TestCase):
    def setUp(self) -> None:
        self.kit: Kit = _ln_host_fixtures.make_kit(self)
        self.paths = ln_paths.paths_for(self.kit.home)

    def main(self, *argv: str) -> int:
        return linernotes.main(list(argv), prog=PROG, host=self.kit.host)

    def out(self) -> str:
        return self.kit.out.getvalue()

    def err(self) -> str:
        return self.kit.err.getvalue()

    def answer(self, url: str, body: bytes | Exception) -> None:
        self.kit.fetch.responses[url] = body

    def albums(self) -> Path:
        root = self.kit.home / "Albums"
        write_track(root / ARTIST / "Low Tide" / "01.mp3", ARTIST, "Low Tide", MBID_1)
        return root

    def cache(self) -> sqlite3.Connection:
        conn = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(conn.close)
        return conn


class ParserTest(unittest.TestCase):
    COMMANDS = (
        "bulk", "watch", "fetch", "review", "override", "show",
        "status", "install", "uninstall",
    )  # fmt: skip

    def help_of(self, *argv: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            linernotes.build_parser(PROG).parse_args([*argv, "--help"])
        self.assertEqual(caught.exception.code, 0)
        return " ".join(out.getvalue().split())

    def test_every_command_states_prerequisites_and_exit_codes(self) -> None:
        for command in self.COMMANDS:
            with self.subTest(command=command):
                text = self.help_of(command)
                self.assertIn("Prerequisites:", text)
                self.assertIn("Exit codes:", text)
        self.assertIn("Exit codes:", self.help_of())

    def test_the_watch_interval_and_daily_time_come_from_their_constants(self) -> None:
        with (
            mock.patch.object(ln_run, "WATCH_INTERVAL_S", 90.0),
            mock.patch.object(linernotes.ln_agents, "DAILY_TIME", "04:15"),
        ):
            self.assertIn("a pass every 90 seconds", self.help_of("watch"))
            self.assertIn("a daily bulk run at 04:15", self.help_of("install"))

    def test_defaults_are_shown(self) -> None:
        self.assertIn("(default: False)", self.help_of("bulk"))
        self.assertIn("(default: False)", self.help_of("install"))

    def refused(self, *argv: str) -> str:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            linernotes.main(list(argv), prog=PROG, host=mock.Mock())
        self.assertEqual(caught.exception.code, 2)
        return err.getvalue()

    def test_override_refuses_mbid_with_no_match(self) -> None:
        self.assertIn("not allowed with", self.refused(
            "override", "--artist", ARTIST, "--mbid", MBID_1, "--no-match"
        ))  # fmt: skip

    def test_override_forms_that_do_not_fit_are_usage_errors(self) -> None:
        image = "cover.jpg"
        for argv in (
            ("override",),
            ("override", "--artist", ARTIST),
            ("override", "--artist", ARTIST, "--no-match", "--cover-key", "k"),
            ("override", "--artist", ARTIST, "--no-match", "--photo-credit", "c"),
            ("override", "--artist", ARTIST, "--no-match", "--image", image),
            ("override", "--cover-key", "catalog-1700000001"),
            *(
                (
                    "override",
                    "--cover-key",
                    "catalog-1700000001",
                    "--image",
                    image,
                    *answer,
                )
                for answer in (
                    ("--mbid", MBID_1),
                    ("--no-match",),
                    ("--summary-file", "s.txt"),
                    ("--photo", "p.jpg"),
                )
            ),
        ):
            with self.subTest(argv=argv):
                self.assertIn("override:", self.refused(*argv))

    def test_fetch_needs_an_artist(self) -> None:
        self.refused("fetch")


class BulkTest(CliCase):
    def test_no_albums_folder_anywhere_is_2(self) -> None:
        self.assertEqual(self.main("bulk"), 2)
        self.assertIn("ERROR: no albums folder", self.err())

    def test_the_given_folder_is_walked(self) -> None:
        self.answer(relation_url(MBID_1), NO_RELATIONS)
        self.assertEqual(self.main("bulk", "--albums", str(self.albums())), 0)
        self.assertIn("sure  Velvet Orchard  sure, no Wikipedia summary", self.out())

    def test_the_configured_folder_is_the_default(self) -> None:
        ln_paths.write_albums_dir(self.kit.home, self.albums())
        self.answer(relation_url(MBID_1), NO_RELATIONS)
        self.assertEqual(self.main("bulk"), 0)
        self.assertIn("sure  Velvet Orchard  sure, no Wikipedia summary", self.out())

    def test_a_failure_is_1_and_retry_failed_retries_it_at_once(self) -> None:
        error = urllib.error.HTTPError(relation_url(MBID_1), 500, "x", Message(), None)
        self.answer(relation_url(MBID_1), error)
        albums = str(self.albums())
        self.assertEqual(self.main("bulk", "--albums", albums), 1)
        self.answer(relation_url(MBID_1), NO_RELATIONS)
        self.assertEqual(self.main("bulk", "--albums", albums), 0)
        self.assertIn("1 skipped", self.out())
        self.assertEqual(self.main("bulk", "--albums", albums, "--retry-failed"), 0)
        self.assertIn("sure  Velvet Orchard  sure, no Wikipedia summary", self.out())

    def test_a_bad_overrides_file_is_one_error_line_and_2(self) -> None:
        self.paths.root.mkdir(parents=True)
        self.paths.overrides_file.write_text(
            "[artist]\nx = 1\n", encoding="utf-8", newline="\n"
        )
        self.assertEqual(self.main("bulk", "--albums", str(self.albums())), 2)
        self.assertTrue(self.err().startswith("ERROR: "))
        self.assertEqual(len(self.err().splitlines()), 1)


class WatchTest(CliCase):
    def test_once_with_no_store_is_a_quiet_0(self) -> None:
        self.assertEqual(self.main("watch", "--once"), 0)
        self.assertEqual(self.out(), "")

    def test_once_against_a_store_of_another_schema_is_one_error_line_and_2(
        self,
    ) -> None:
        self.paths.store_db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.paths.store_db)
        conn.execute("PRAGMA user_version = 999")
        conn.close()
        self.assertEqual(self.main("watch", "--once"), 2)
        self.assertEqual(
            self.err().splitlines(),
            [f"ERROR: store schema 999 is not the one this listensmith reads "
             f"({store_db.SCHEMA_VERSION})"],
        )  # fmt: skip

    def test_the_loop_builds_a_fresh_context_each_pass(self) -> None:
        def one_pass(make_ctx: object, **_kwargs: object) -> int:
            assert callable(make_ctx)
            ctx = make_ctx()
            self.assertEqual(ctx.now(), NOW_EPOCH)
            ctx.cache.close()
            return 0

        with mock.patch.object(ln_run, "watch_loop", side_effect=one_pass) as loop:
            self.assertEqual(self.main("watch"), 0)
        loop.assert_called_once()


class WatchRecordsTest(CliCase):
    def test_a_refused_overrides_file_is_recorded_as_a_failed_pass(self) -> None:
        self.paths.root.mkdir(parents=True)
        self.paths.overrides_file.write_text(
            "[artist]\nx = 1\n", encoding="utf-8", newline="\n"
        )
        real_loop = ln_run.watch_loop

        def one_pass(make_ctx: object, **kwargs: object) -> int:
            kwargs.update(sleep=lambda _: None, stop=iter([False, True]).__next__)
            return real_loop(make_ctx, **kwargs)  # type: ignore[arg-type]  # forwarded as given

        with mock.patch.object(ln_run, "watch_loop", side_effect=one_pass):
            self.assertEqual(self.main("watch"), 0)
        conn = self.cache()
        self.assertEqual(
            ln_cache.get_meta(conn, ln_cache.PASS_FAILED_REASON), "OverrideError"
        )


class FetchTest(CliCase):
    def test_a_tagged_style_mbid_is_sure_and_0(self) -> None:
        self.answer(relation_url(MBID_1), NO_RELATIONS)
        code = self.main(
            "fetch", "--artist", ARTIST, "--album", "Low Tide", "--mbid", MBID_1.upper()
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            self.out(), "sure  Velvet Orchard  sure, no Wikipedia summary\n"
        )

    def test_without_an_mbid_the_search_decides(self) -> None:
        search = {"artists": [{"id": MBID_2, "name": ARTIST}]}
        self.answer(ln_musicbrainz.search_url(ARTIST), json.dumps(search).encode())
        groups = {"release-group-count": 0, "release-groups": []}
        self.answer(
            f"{ln_musicbrainz.BASE}/release-group?artist={MBID_2}&fmt=json"
            f"&limit={ln_musicbrainz.GROUP_PAGE}&offset=0",
            json.dumps(groups).encode(),
        )
        self.assertEqual(
            self.main("fetch", "--artist", ARTIST, "--album", "Low Tide"), 0
        )
        self.assertEqual(
            self.out(), "review  Velvet Orchard  1 candidates, 0 matched an album\n"
        )

    def test_an_invalid_mbid_is_refused_naming_the_option_never_the_value(self) -> None:
        self.assertEqual(self.main("fetch", "--artist", ARTIST, "--mbid", "../x?y"), 1)
        self.assertIn("ERROR: --mbid", self.err())
        self.assertNotIn("../x?y", self.err())
        self.assertEqual(self.kit.fetch.calls, [])

    def test_a_failure_is_1(self) -> None:
        error = urllib.error.HTTPError(relation_url(MBID_1), 500, "x", Message(), None)
        self.answer(relation_url(MBID_1), error)
        self.assertEqual(self.main("fetch", "--artist", ARTIST, "--mbid", MBID_1), 1)
        self.assertTrue(self.out().startswith("failed  Velvet Orchard  "))

    def test_a_blank_name_is_refused(self) -> None:
        self.assertEqual(self.main("fetch", "--artist", "  "), 1)
        self.assertIn("ERROR: --artist is blank", self.err())


class ReviewTest(CliCase):
    def test_nothing_waiting(self) -> None:
        self.assertEqual(self.main("review"), 0)
        self.assertEqual(self.out(), "nothing to review\n")

    def test_candidates_misses_and_the_commands_that_answer_them(self) -> None:
        conn = self.cache()
        key = ln_names.artist_key(ARTIST)
        reason = "2 candidates, 0 matched an album"
        ln_cache.put_artist(
            conn, key=key, name=ARTIST, state="review", now=NOW_EPOCH, reason=reason
        )
        ln_cache.put_candidates(conn, key, [
            Verdict(Candidate(MBID_2, ARTIST, "the invented one"), ("Low Tide",)),
            Verdict(Candidate(MBID_3, "Velvet Orchard's", ""), ()),
        ])  # fmt: skip
        ln_cache.put_cover(
            conn, key="catalog-1700000001", state="review", now=NOW_EPOCH,
            artist="Marigold Static", album="Night Transit", reason="no sure match",
        )  # fmt: skip
        self.assertEqual(self.main("review"), 0)
        self.assertEqual(
            self.out().splitlines(),
            [
                f"artist: {ARTIST} ({reason})",
                f"  {MBID_2}  {ARTIST} (the invented one)  matched: Low Tide",
                f"  {MBID_3}  Velvet Orchard's  matched: none",
                "  answer with one of:",
                f"    {PROG} override --artist='Velvet Orchard' --mbid={MBID_2}",
                f"    {PROG} override --artist='Velvet Orchard' --mbid={MBID_3}",
                f"    {PROG} override --artist='Velvet Orchard' --no-match",
                "cover: Marigold Static / Night Transit (no sure match)",
                f"  answer: {PROG} override --cover-key=catalog-1700000001 --image=FILE",
            ],
        )


class ReviewCommandsParseTest(CliCase):
    """Every command review prints parses back to the ruling it names."""

    NAMES = ("Velvet Orchard", "Velvet Orchard's", "-Velvet", "--no-match")

    def test_each_printed_command_parses_back(self) -> None:
        conn = self.cache()
        for name in self.NAMES:
            key = ln_names.artist_key(name) or "dash"
            ln_cache.put_artist(
                conn, key=key, name=name, state="review", now=NOW_EPOCH, reason="r"
            )
            ln_cache.put_candidates(
                conn, key, [Verdict(Candidate(MBID_2, name, ""), ())]
            )
        ln_cache.put_cover(
            conn, key="catalog-1700000001", state="review", now=NOW_EPOCH
        )
        self.main("review")
        commands = [
            line.strip().removeprefix("answer: ")
            for line in self.out().splitlines()
            if PROG in line
        ]
        parser = linernotes.build_parser(PROG)
        seen: set[tuple[object, ...]] = set()
        for command in commands:
            words = shlex.split(command)[len(PROG.split()) :]
            args = parser.parse_args(words)
            seen.add((args.artist, args.mbid, args.no_match, args.cover_key))
        expected: set[tuple[object, ...]] = {
            (n, MBID_2, False, None) for n in self.NAMES
        }
        expected |= {(n, None, True, None) for n in self.NAMES}
        expected.add((None, None, False, "catalog-1700000001"))
        self.assertEqual(seen, expected)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
