"""Tests for the shared fixtures: the tripwire, the clock, the images and the audio files."""

from __future__ import annotations

import socket
import subprocess
import sys
import unittest
from unittest import mock

import _rl_fixtures
import _rl_host_fixtures
import launchd_agent
import make_library  # the sample's builders, on sys.path once _rl_fixtures is imported
import mutagen
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.mp4 import MP4
from rl_types import Art

if sys.platform == "win32":
    # POSIX only: Unix sockets and the fake launchd; also lets a win32 type-check pass skip them.
    raise unittest.SkipTest("the relay runs on POSIX only")

#: RFC 5737's first documentation address: never a real host.
_DOCUMENTATION_IP = "192.0.2.1"


class TripwireTest(unittest.TestCase):
    def test_a_public_address_is_refused(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            with self.assertRaises(AssertionError):
                sock.connect((_DOCUMENTATION_IP, 9))
            with self.assertRaises(AssertionError):
                sock.connect_ex((_DOCUMENTATION_IP, 9))

    def test_loopback_passes_the_tripwire(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
                self.assertEqual(client.connect_ex(server.getsockname()), 0)

    def test_a_unix_path_passes_the_tripwire(self) -> None:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            _rl_fixtures.refuse_unless_loopback(sock, "/invented/relay.sock")


class ClockTest(unittest.TestCase):
    def test_the_clock_moves_only_when_told(self) -> None:
        clock = _rl_fixtures.FakeClock()
        self.assertEqual(clock(), _rl_fixtures.CLOCK_START)
        clock.advance(2.5)
        self.assertEqual(clock(), _rl_fixtures.CLOCK_START + 2.5)


class ImageTest(unittest.TestCase):
    def test_the_images_carry_their_formats_markers(self) -> None:
        self.assertTrue(_rl_fixtures.tiny_png().startswith(b"\x89PNG\r\n\x1a\n"))
        jpeg = _rl_fixtures.tiny_jpeg()
        self.assertEqual((jpeg[:2], jpeg[-2:]), (b"\xff\xd8", b"\xff\xd9"))


class AudioFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self)
        self.jpeg = Art(_rl_fixtures.tiny_jpeg(), "image/jpeg")
        self.png = Art(_rl_fixtures.tiny_png(), "image/png")

    def test_an_mp3_with_lyrics_and_a_picture(self) -> None:
        path = _rl_fixtures.make_mp3(
            self.folder / "a" / "song.mp3",
            title="Harbor Lights at Noon",
            artist="The Paper Lanterns",
            album="Saltwater Almanac",
            sylt=[(0, "harbor"), (1500, "lights")],
            uslt="harbor lights",
            pictures=(self.jpeg,),
        )
        tags = ID3(path)
        self.assertEqual(str(tags["TIT2"]), "Harbor Lights at Noon")
        self.assertEqual(tags.getall("SYLT")[0].text, [("harbor", 0), ("lights", 1500)])
        self.assertEqual(tags.getall("USLT")[0].text, "harbor lights")
        self.assertEqual(tags.getall("APIC")[0].data, self.jpeg.data)
        self.assertIsNotNone(mutagen.File(path))

    def test_a_bare_mp3_has_no_album(self) -> None:
        path = _rl_fixtures.make_mp3(
            self.folder / "bare.mp3", title="T", artist="A", album=None
        )
        self.assertNotIn("TALB", ID3(path))

    def test_an_m4a_with_lyrics_and_both_cover_kinds(self) -> None:
        path = _rl_fixtures.make_m4a(
            self.folder / "song.m4a",
            title="Night Ferry Waltz",
            artist="The Paper Lanterns",
            album="Saltwater Almanac",
            lyrics="the ferry turns",
            pictures=(self.png, self.jpeg),
        )
        tags = MP4(path).tags
        assert tags is not None
        self.assertEqual(tags["\xa9lyr"], ["the ferry turns"])
        self.assertEqual(
            [bytes(cover) for cover in tags["covr"]], [self.png.data, self.jpeg.data]
        )

    def test_a_bare_m4a(self) -> None:
        path = _rl_fixtures.make_m4a(
            self.folder / "bare.m4a", title="T", artist="A", album=None
        )
        tags = MP4(path).tags
        assert tags is not None
        self.assertNotIn("\xa9alb", tags)
        self.assertNotIn("covr", tags)

    def test_a_flac_with_lyrics_and_a_picture(self) -> None:
        path = _rl_fixtures.make_flac(
            self.folder / "song.flac",
            title="Lamplighter",
            artist="The Paper Lanterns",
            album="Saltwater Almanac",
            lyrics="lamps along the quay",
            pictures=(self.png,),
        )
        tags = FLAC(path)
        self.assertEqual(tags["lyrics"], ["lamps along the quay"])
        self.assertEqual(tags.pictures[0].mime, "image/png")

    def test_a_bare_flac(self) -> None:
        path = _rl_fixtures.make_flac(
            self.folder / "bare.flac", title="T", artist="A", album=None
        )
        tags = FLAC(path)
        self.assertNotIn("album", tags)
        self.assertEqual(tags.pictures, [])


class SharedBuildersTest(unittest.TestCase):
    """The fixtures build their MP3s and PNGs with the sample's builders, not a copy."""

    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self)

    def test_the_mp3_audio_is_the_samples_silent_frames(self) -> None:
        marker = b"invented audio"
        with mock.patch.object(make_library, "silent_mp3", return_value=marker):
            path = _rl_fixtures.make_mp3(
                self.folder / "song.mp3", title="T", artist="A", album=None
            )
        self.assertTrue(path.read_bytes().endswith(marker))

    def test_the_png_chunks_come_from_the_samples_chunk_writer(self) -> None:
        with mock.patch.object(
            make_library, "png_chunk", wraps=make_library.png_chunk
        ) as writer:
            png = _rl_fixtures.tiny_png()
        kinds = [call.args[0] for call in writer.call_args_list]
        self.assertEqual(kinds, [b"IHDR", b"IDAT", b"IEND"])
        self.assertTrue(png.startswith(make_library.PNG_SIGNATURE))

    def test_the_sylt_frame_comes_from_the_samples_builder(self) -> None:
        lines = [(0, "harbor"), (1500, "lights")]
        with mock.patch.object(
            make_library, "sylt_frame", wraps=make_library.sylt_frame
        ) as builder:
            _rl_fixtures.make_mp3(
                self.folder / "song.mp3", title="T", artist="A", album=None, sylt=lines
            )
        builder.assert_called_once_with(lines)


class HostKitTest(unittest.TestCase):
    def test_the_fake_launchd_loads_and_unloads(self) -> None:
        kit = _rl_host_fixtures.make_kit(self)
        launchctl = kit.host.launchctl
        target = launchd_agent.service_target(launchctl.uid, "invented.relay")
        printed = launchctl.run(["launchctl", "print", target], 5.0)
        self.assertEqual(printed.returncode, _rl_host_fixtures.ABSENT_RC)
        launchctl.run(
            ["launchctl", "bootstrap", "gui/0", "/x/invented.relay.plist"], 5.0
        )
        self.assertIn("invented.relay", kit.launchd.loaded)
        launchctl.run(["launchctl", "bootout", target], 5.0)
        self.assertEqual(kit.launchd.loaded, set())
        launchctl.sleep(1.5)
        self.assertEqual(launchctl.clock(), 1.5)

    def test_a_refused_bootstrap_loads_nothing(self) -> None:
        kit = _rl_host_fixtures.make_kit(self)
        kit.launchd.refuse.add("invented.relay")
        kit.host.launchctl.run(
            ["launchctl", "bootstrap", "gui/0", "/x/invented.relay.plist"], 5.0
        )
        self.assertEqual(kit.launchd.loaded, set())

    def test_the_fake_git_answers_outside_a_repository(self) -> None:
        kit = _rl_host_fixtures.make_kit(self)
        answer: subprocess.CompletedProcess[str] = kit.host.run(["git", "status"], 5.0)
        self.assertEqual(answer.returncode, _rl_host_fixtures.NOT_A_REPO_RC)
        self.assertEqual(kit.git.calls, [["git", "status"]])
        self.assertEqual(kit.host.clock(), _rl_fixtures.CLOCK_START)

    def test_the_fake_git_cannot_change_into_a_file_as_real_git_cannot(self) -> None:
        kit = _rl_host_fixtures.make_kit(self)
        file = kit.home / "invented.toml"
        file.write_text("", encoding="utf-8", newline="\n")
        kit.git.rc = 0
        answer = kit.host.run(["git", "-C", str(file), "rev-parse"], 5.0)
        self.assertEqual(answer.returncode, 128)
        self.assertEqual(
            answer.stderr, f"fatal: cannot change to '{file}': Not a directory\n"
        )
        folder = kit.host.run(["git", "-C", str(kit.home), "rev-parse"], 5.0)
        self.assertEqual(folder.returncode, 0)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
