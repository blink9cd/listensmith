"""Tests that a name from a tag, the store or a file name never drives the terminal.

`review` prints commands the listener copies, so an escape sequence or a direction override
in an artist or album name could forge or hide a line. Every line `ln_cli.say`,
`ln_cli.complain` and `ln_run`'s prints emit goes through `stdio_utf8.spell_unsafe`; these
tests hold one hostile name (an ESC sequence and a right-to-left override) and check that
neither raw character reaches either stream, on each route a name takes.
"""

from __future__ import annotations

import io
import shlex
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_artist
import ln_cache
import ln_cli
import ln_cli_browse
import ln_names
import ln_overrides
import ln_run
from _ln_cases import SEED, CliCase, RunCase, settle_artist
from _ln_fixtures import MBID_2
from _ln_host_fixtures import NOW_EPOCH
from ln_types import ArtistSeed, Candidate, Context, Outcome, Verdict

#: ESC opening an OSC 8 hyperlink, then a right-to-left override: both act on a terminal.
ESC: str = "\x1b"
RLO: str = "\u202e"
HOSTILE = f"Velvet{ESC}]8;;https://example.invalid/{ESC}\\ Orchard{RLO}3pm.gpj"
#: The two raw characters, neither of which may reach a stream.
RAW = (ESC, RLO)
#: An invented Hebrew-script name holding a right-to-left mark, as real names do.
RLM_NAME = "\u05dc\u05d4\u05e7\u05d4\u200f \u05d9\u05e8\u05d7"


class TerminalCase(unittest.TestCase):
    def assert_spelled(self, text: str) -> None:
        """`text` holds neither raw character, and does hold their spelled escapes."""
        for char in RAW:
            self.assertNotIn(char, text)
        self.assertIn("\\x1b", text)
        self.assertIn("\\u202e", text)


class SayAndComplainTest(TerminalCase):
    def test_say_spells_a_hostile_line(self) -> None:
        kit = _ln_host_fixtures.make_kit(self)
        ln_cli.say(kit.host, HOSTILE)
        self.assert_spelled(kit.out.getvalue())

    def test_complain_spells_a_hostile_line(self) -> None:
        kit = _ln_host_fixtures.make_kit(self)
        ln_cli.complain(kit.host, HOSTILE)
        self.assertTrue(kit.err.getvalue().startswith("ERROR: "))
        self.assert_spelled(kit.err.getvalue())

    def test_a_plain_line_is_unchanged(self) -> None:
        kit = _ln_host_fixtures.make_kit(self)
        ln_cli.say(kit.host, "Café Lantern / 夜")
        self.assertEqual(kit.out.getvalue(), "Café Lantern / 夜\n")


class StrictStreamTest(unittest.TestCase):
    def test_a_lone_surrogate_is_spelled_not_raised_on_a_strict_stream(self) -> None:
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="utf-8", errors="strict", newline="\n")
        ln_run.emit("Velvet\udcff Orchard", stream)
        stream.flush()
        self.assertEqual(raw.getvalue(), b"Velvet\\udcff Orchard\n")


class CommandTest(CliCase, TerminalCase):
    def test_review_spells_a_hostile_artist_and_cover(self) -> None:
        conn = self.cache()
        key = ln_names.artist_key(HOSTILE) or "hostile"
        ln_cache.put_artist(
            conn, key=key, name=HOSTILE, state="review", now=NOW_EPOCH, reason="r"
        )
        ln_cache.put_candidates(
            conn, key, [Verdict(Candidate(MBID_2, HOSTILE, HOSTILE), ())]
        )
        ln_cache.put_cover(
            conn, key="catalog-1700000001", state="review", now=NOW_EPOCH,
            artist=HOSTILE, album=HOSTILE, reason="r",
        )  # fmt: skip
        self.assertEqual(self.main("review"), 0)
        self.assert_spelled(self.out())

    def printed_artist_values(self) -> list[str]:
        """The `--artist=` value of each copyable command `review` printed, as a shell reads it."""
        values = []
        for line in self.out().splitlines():
            if " override " in line:
                words = shlex.split(line)
                values += [
                    w.split("=", 1)[1] for w in words if w.startswith("--artist=")
                ]
        return values

    def test_a_review_command_for_a_name_with_controls_keys_to_its_row(self) -> None:
        conn = self.cache()
        keys = set()
        for name in (RLM_NAME, HOSTILE):
            key = ln_names.artist_key(name)
            keys.add(key)
            ln_cache.put_artist(
                conn, key=key, name=name, state="review", now=NOW_EPOCH, reason="r"
            )
            ln_cache.put_candidates(
                conn, key, [Verdict(Candidate(MBID_2, "x", "x"), ())]
            )
        self.assertEqual(self.main("review"), 0)
        values = self.printed_artist_values()
        self.assertEqual(len(values), 4)  # per artist, the MBID answer and --no-match
        self.assertEqual({ln_names.artist_key(value) for value in values}, keys)

    def test_a_name_emit_would_spell_carries_its_key(self) -> None:
        # A lone surrogate: `printable` spells it, though `spell_unsafe` passes it.
        name = "Velvet\udcff Orchard"
        self.assertEqual(ln_cli.answer_name(name), ln_names.artist_key(name))

    def test_show_of_an_unheld_hostile_name_is_spelled(self) -> None:
        self.assertEqual(self.main("show", "--artist", HOSTILE), 1)
        self.assert_spelled(self.out())

    def test_a_refusal_quoting_a_hostile_name_is_spelled(self) -> None:
        with mock.patch.object(
            ln_cli_browse, "run_show", side_effect=ln_overrides.OverrideError(HOSTILE)
        ):
            self.assertEqual(self.main("show", "--artist", "x"), 2)
        self.assert_spelled(self.err())


class RunPrintsTest(RunCase, TerminalCase):
    def hostile_outcome(self, ctx: Context, seed: ArtistSeed, **kw: bool) -> Outcome:
        return Outcome("k", HOSTILE, "failed", HOSTILE)

    def bulk_with(self, walk: object) -> None:
        albums = self.home / "Albums"
        albums.mkdir()
        with (
            mock.patch.object(ln_run.ln_tags, "seeds_from_folder", side_effect=walk),
            mock.patch.object(
                ln_artist, "fetch_artist", side_effect=self.hostile_outcome
            ),
        ):
            ln_run.bulk(
                self.ctx(), albums, retry_failed=False, out=self.out,
                err=self.out, sleep=lambda _s: None,
            )  # fmt: skip

    def test_bulk_spells_an_outcome_and_an_unreadable_file_name(self) -> None:
        def walk(root: Path, *, on_skip: object, on_song: object) -> list[ArtistSeed]:
            assert callable(on_skip)
            on_skip(f"{HOSTILE}.mp3")
            return [SEED]

        self.bulk_with(walk)
        self.assert_spelled(self.out.getvalue())
        self.assertIn("unreadable Velvet\\x1b", self.out.getvalue())

    def test_a_watch_pass_summary_is_spelled(self) -> None:
        outcome = Outcome("k", HOSTILE, "sure", "found")
        with mock.patch.object(ln_run, "_fetch_new", return_value=[outcome]):
            ln_run.watch_pass(self.ctx(), out=self.out)
        self.assert_spelled(self.out.getvalue())

    def test_the_settled_stand_in_still_prints_plainly(self) -> None:
        with mock.patch.object(ln_artist, "fetch_artist", side_effect=settle_artist):
            albums = self.home / "Albums"
            albums.mkdir()
            with mock.patch.object(
                ln_run.ln_tags, "seeds_from_folder", return_value=[SEED]
            ):
                ln_run.bulk(
                    self.ctx(), albums, retry_failed=False, out=self.out,
                    err=self.out, sleep=lambda _s: None,
                )  # fmt: skip
        self.assertIn("sure  Marigold Static  found", self.out.getvalue())


#: The folder this suite ships in, and the text files whose characters it checks.
FOLDER = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = frozenset(
    {".py", ".md", ".txt", ".json", ".toml", ".sh", ".html", ".js", ".css", ".lrc"}
)
#: The categories checked: controls, format characters (bidi overrides, zero-width
#: marks), and the line and paragraph separators `spell_unsafe` also treats as unsafe.
UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})
#: The control characters a text file may hold raw; every other unsafe one is written as
#: its escape, because a raw one reorders or hides what a reader sees in a diff or a page.
ALLOWED_RAW = frozenset({"\t", "\n", "\r"})


class ShippedTextTest(unittest.TestCase):
    def test_no_shipped_text_file_holds_a_raw_control_or_format_character(self) -> None:
        found = []
        for path in sorted(FOLDER.rglob("*")):
            if path.suffix not in TEXT_SUFFIXES or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            if any(
                unicodedata.category(char) in UNSAFE_CATEGORIES
                and char not in ALLOWED_RAW
                for char in text
            ):
                found.append(path.relative_to(FOLDER).as_posix())
        self.assertEqual(found, [])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
