"""Tests for the lyrics nudge end to end: `POST /1/lyrics-offset`, the table, the answers.

A nudge is saved for the shown track, the next `/lyrics/<key>` carries the new timing,
and the `now` frame is pushed again carrying `lyrics_offset_ms`. The route takes the
write's guards in the write's order. Every artist, title, path and token is invented,
and the table is written under a temporary home.
"""

from __future__ import annotations

import json
import unittest
from typing import Any, cast
from unittest import mock

import _rl_fixtures
import _rl_host_fixtures
import _rl_server_fixtures as fx
import rl_cli
import rl_config
import rl_offsets
import rl_relay
import rl_server
import rl_tracks
from rl_types import TimedLyrics


#: The invented `.lrc`'s line stamps, as `fx.LRC` writes them.
LINE_MS = [12000, 15500]
#: Its one worded line's word stamps.
WORD_MS = [12000, 12600]


class OffsetCase(fx.ServerCase):
    def setUp(self) -> None:
        super().setUp()
        self.table_path = rl_offsets.table_path(self.home)
        self.tracks.offsets = rl_offsets.OffsetTable(
            self.table_path, on_problem=self.problems.append
        )
        self.inbox = self.hub.subscribe()

    def nudge(
        self,
        key: str,
        step: str,
        *,
        token: str | None = None,
        peer: str = fx.LOOPBACK,
        **kw: Any,
    ) -> fx.Response:
        """A POST of one nudge request from `peer`, with the relay's token by default."""
        body = kw.pop("body", json.dumps({"key": key, "step": step}).encode())
        self.as_peer(peer)
        headers = {"Authorization": f"Token {self.token if token is None else token}"}
        return self.call(
            "POST", rl_server.LYRICS_OFFSET_PATH, body=body, headers=headers, **kw
        )

    def lyric_times(self, key: str) -> tuple[list[int], list[int]]:
        """The line stamps and the first line's word stamps `/lyrics/<key>` answers."""
        answer = self.read(f"/lyrics/{key}").json()
        lines = answer["lines"]
        return [line["ms"] for line in lines], [w["ms"] for w in lines[0]["words"]]

    def last_frame(self) -> dict[str, object] | None:
        """The newest `now` frame pushed since the last call, or None."""
        assert self.inbox is not None
        frame = self.inbox.next_frame(0)
        if frame is None:
            return None
        data = frame.decode("utf-8").split("\n")[1]
        return cast(dict[str, object], json.loads(data[len("data: ") :]))

    def stream_body(self) -> bytes:
        """The contract's sample as radio with no file path, so the track is a stream."""
        document = json.loads(self.body(ls_source="radio"))
        del document["payload"][0]["track_metadata"]["additional_info"]["ls_file_path"]
        return json.dumps(document).encode("utf-8")


class NudgeTest(OffsetCase):
    def test_earlier_saves_reserves_and_pushes_the_new_timing(self) -> None:
        key = self.shown_key(self.track())
        self.last_frame()
        answer = self.nudge(key, "earlier")
        self.assertEqual(
            (answer.status, answer.json()), (200, {"lyrics_offset_ms": 250})
        )
        self.assertEqual(self.lyric_times(key), ([11750, 15250], [11750, 12350]))
        frame = self.last_frame()
        assert frame is not None
        self.assertEqual((frame["key"], frame["lyrics_offset_ms"]), (key, 250))
        saved = json.loads(self.table_path.read_text(encoding="utf-8"))
        self.assertEqual(list(saved["offsets"].values()), [250])

    def test_later_and_reset(self) -> None:
        key = self.shown_key(self.track())
        self.assertEqual(self.lyric_times(key)[0], LINE_MS)
        self.assertEqual(self.nudge(key, "later").json(), {"lyrics_offset_ms": -250})
        self.assertEqual(self.lyric_times(key)[0], [12250, 15750])
        self.assertEqual(self.nudge(key, "reset").json(), {"lyrics_offset_ms": 0})
        self.assertEqual(self.lyric_times(key), (LINE_MS, WORD_MS))
        frame = self.last_frame()
        assert frame is not None
        self.assertNotIn("lyrics_offset_ms", frame)

    def test_the_lrc_offset_tag_and_the_nudge_add(self) -> None:
        audio = self.track()
        text = "[offset:+1000]\n" + fx.LRC
        audio.with_suffix(".lrc").write_text(text, encoding="utf-8", newline="\n")
        key = self.shown_key(audio)
        self.assertEqual(self.lyric_times(key)[0], [11000, 14500])
        self.nudge(key, "later")
        self.assertEqual(self.lyric_times(key)[0], [11250, 14750])

    def test_a_saved_nudge_is_served_after_a_restart(self) -> None:
        audio = self.track()
        self.nudge(self.shown_key(audio), "earlier")
        fresh = rl_tracks.Tracks(
            roots=[self.root],
            ln_paths=self.paths,
            offsets=rl_offsets.OffsetTable(self.table_path),
        )
        record = _rl_fixtures.now_record(file_path=str(audio))
        resolved = fresh.resolve(record)
        self.assertEqual(fresh.info(resolved).lyrics_offset_ms, 250)
        lines = json.loads(fresh.lyrics_body(resolved))["lines"]
        self.assertEqual(lines[0]["ms"], 11750)

    def test_a_nudge_to_a_track_not_shown_pushes_nothing(self) -> None:
        first = self.shown_key(self.track())
        self.shown_key(self.track(name="04 Tidewater"))
        self.last_frame()
        self.assertEqual(self.nudge(first, "earlier").status, 200)
        self.assertIsNone(self.last_frame())
        self.assertEqual(self.lyric_times(first)[0], [11750, 15250])

    def test_a_nudge_shifts_sylt_lyrics_too(self) -> None:
        audio = _rl_fixtures.make_mp3(
            self.album / "06 Saltwater.mp3",
            title=fx.TITLE,
            artist=fx.ARTIST,
            album=fx.ALBUM,
            sylt=[(2000, "Saltwater"), (4500, "rising")],
        )
        key = self.shown_key(audio)
        self.assertEqual(self.lyric_times(key)[0], [2000, 4500])
        self.assertEqual(self.nudge(key, "earlier").json(), {"lyrics_offset_ms": 250})
        self.assertEqual(self.lyric_times(key)[0], [1750, 4250])

    def test_the_route_is_logged_by_its_class(self) -> None:
        self.nudge("k_none", "earlier")
        self.assertIn("POST lyrics-offset 404", self.log.getvalue())


class NudgeRefusalTest(OffsetCase):
    def test_the_guards_run_in_the_write_s_order(self) -> None:
        key = self.shown_key(self.track())
        self.assertEqual(self.nudge(key, "earlier", peer=fx.HOME_PEER).status, 403)
        host = f"{fx.LOCAL}:{self.port}"
        self.assertEqual(self.nudge(key, "earlier", host=host, token="x").status, 403)
        self.assertEqual(self.nudge(key, "earlier", token="wrong").status, 401)
        big = b" " * (rl_offsets.MAX_REQUEST_BYTES + 1)
        self.assertEqual(self.nudge(key, "earlier", body=big).status, 413)
        self.assertFalse(self.table_path.exists())

    def test_a_request_at_the_cap_is_read(self) -> None:
        key = self.shown_key(self.track())
        body = json.dumps({"key": key, "step": "earlier"}).encode()
        padded = body + b" " * (rl_offsets.MAX_REQUEST_BYTES - len(body))
        self.assertEqual(self.nudge(key, "earlier", body=padded).status, 200)

    def test_a_malformed_body_or_unknown_step_is_400(self) -> None:
        key = self.shown_key(self.track())
        self.assertEqual(self.nudge(key, "sooner").status, 400)
        self.assertEqual(self.nudge(key, "", body=b"{").status, 400)

    def test_an_unknown_key_is_404(self) -> None:
        self.assertEqual(self.nudge("k_unknown", "earlier").status, 404)

    def test_a_stream_or_a_track_without_timed_lyrics_is_409(self) -> None:
        self.assertEqual(self.submit(self.stream_body()).status, 200)
        view = self.relay.current_view()
        assert view.track is not None
        self.assertEqual(self.nudge(view.track.key, "earlier").status, 409)
        key = self.shown_key(self.track(lrc=False, name="05 Quiet"))
        self.assertEqual(self.nudge(key, "earlier").status, 409)

    def test_a_full_table_is_409(self) -> None:
        key = self.shown_key(self.track())
        with mock.patch.object(rl_offsets, "MAX_ENTRIES", 0):
            self.assertEqual(self.nudge(key, "earlier").status, 409)

    def test_a_save_that_fails_is_500_and_named_by_class(self) -> None:
        key = self.shown_key(self.track())
        with mock.patch.object(
            rl_offsets.atomic_write, "replace_bytes", side_effect=PermissionError("x")
        ):
            self.assertEqual(self.nudge(key, "earlier").status, 500)
        self.assertIn(rl_offsets.OFFSETS_UNWRITABLE, self.problems)
        self.assertEqual(self.lyric_times(key)[0], LINE_MS)

    def test_a_refusal_with_an_over_cap_length_reads_nothing(self) -> None:
        key = self.shown_key(self.track())
        big = b" " * (rl_offsets.MAX_REQUEST_BYTES + 1)
        self.assertEqual(
            self.nudge(key, "earlier", token="wrong", body=big).status, 401
        )

    def test_get_on_the_route_is_405(self) -> None:
        answer = self.call("GET", rl_server.LYRICS_OFFSET_PATH)
        self.assertEqual(answer.status, 405)


class RelayNudgeTest(OffsetCase):
    def test_a_key_dropped_while_saving_still_saves(self) -> None:
        audio = self.track()
        key = self.shown_key(audio)
        with mock.patch.object(self.tracks, "renudge", return_value=False) as renudge:
            self.assertEqual(self.relay.nudge_lyrics(key, "earlier"), 250)
        renudge.assert_called_once_with(("file", str(audio)), 250)

    def test_a_track_re_resolved_while_saving_takes_the_new_nudge(self) -> None:
        # The race: `submit` resolves outside the relay's lock, so while the table saves
        # the nudged track can drop and be read again under a new key, its copy taking
        # the nudge the table held before the save.
        audio = self.track()
        record = _rl_fixtures.now_record(file_path=str(audio))
        other = _rl_fixtures.now_record(file_path=str(self.track(name="04 Tidewater")))
        key = self.tracks.resolve(record).key
        real_step = self.tracks.offsets.step
        again: list[rl_tracks.Resolved] = []

        def racing_step(file_path: str, step: str) -> int:
            with mock.patch.object(rl_tracks, "CAPACITY", 1):
                self.tracks.resolve(other)
                again.append(self.tracks.resolve(record))
            return real_step(file_path, step)

        with mock.patch.object(self.tracks.offsets, "step", side_effect=racing_step):
            self.assertEqual(self.relay.nudge_lyrics(key, "earlier"), 250)
        (fresh,) = again
        self.assertNotEqual(fresh.key, key)
        held = self.tracks.get(fresh.key)
        assert held is not None
        self.assertEqual(held.nudge_ms, 250)
        self.assertEqual(self.lyric_times(fresh.key)[0], [11750, 15250])

    def test_a_held_track_nothing_follows_is_nudged_without_a_push(self) -> None:
        record = _rl_fixtures.now_record(file_path=str(self.track()))
        key = self.tracks.resolve(record).key
        self.assertEqual(self.relay.nudge_lyrics(key, "later"), -250)
        self.assertIsNone(self.last_frame())

    def test_refusals_name_their_reason(self) -> None:
        self.assertEqual(
            self.relay.nudge_lyrics("k_unknown", "earlier"), rl_relay.UNKNOWN_KEY
        )

    def test_renudge_of_a_dropped_key_is_false(self) -> None:
        self.assertFalse(self.tracks.renudge(("file", "/m/none.mp3"), 250))

    def test_the_held_track_answers_its_identity(self) -> None:
        key = self.shown_key(self.track())
        held = self.tracks.held_track(key)
        assert held is not None
        identity, resolved = held
        self.assertEqual(identity[0], "file")
        self.assertIsInstance(resolved.lyrics, TimedLyrics)
        self.assertIsNone(self.tracks.held_track("k_unknown"))


class ServeTableTest(unittest.TestCase):
    def test_serve_reads_the_saved_table_from_the_home(self) -> None:
        kit = _rl_host_fixtures.make_kit(self)
        path, song = rl_offsets.table_path(kit.home), "/m/01 Invented Song.mp3"
        document = {"version": 1, "offsets": {song: 750}}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        config = rl_config.RelayConfig(
            port=0, roots=(kit.home,), local_name=fx.LOCAL, idle_after_s=300
        )
        relay = rl_cli.build_relay(kit.host, config, None)
        self.addCleanup(relay.close)
        self.assertEqual(relay.tracks.offsets.path, path)
        self.assertEqual(relay.tracks.offsets.get(song), 750)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
