"""Tests for ln_http: the pacing, the failure wrapping, the user agent and the image check."""

from __future__ import annotations

import http.client
import socket
import tempfile
import tomllib
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

import _ln_fixtures
import contract
import ln_http

PROJECT = Path(__file__).resolve().parents[2]


def raising(error: BaseException):  # type: ignore[no-untyped-def]  # a test helper
    def fetch(url: str, timeout: float) -> bytes:
        raise error

    return fetch


class TripwireTest(unittest.TestCase):
    def test_refuses_a_public_address(self) -> None:
        with self.assertRaises(AssertionError):
            socket.create_connection(("192.0.2.1", 443), timeout=0.1)

    def test_refuses_a_public_socket_connect(self) -> None:
        with socket.socket(socket.AF_INET) as sock, self.assertRaises(AssertionError):
            sock.connect(("192.0.2.1", 443))

    def test_refuses_a_public_connect_ex(self) -> None:
        with socket.socket(socket.AF_INET) as sock, self.assertRaises(AssertionError):
            sock.connect_ex(("192.0.2.1", 443))

    def test_refuses_a_public_urlopen(self) -> None:
        import urllib.request

        with self.assertRaises(AssertionError):
            urllib.request.urlopen("https://example.invalid/", timeout=1)
        with self.assertRaises(AssertionError):
            urllib.request.urlopen(
                urllib.request.Request("https://example.invalid/"), timeout=1
            )

    def test_allows_a_loopback_connect_to_reach_the_socket(self) -> None:
        with socket.socket(socket.AF_INET) as sock:
            sock.settimeout(0.2)
            with self.assertRaises(OSError):
                sock.connect(("127.0.0.1", 1))

    def test_a_unix_socket_is_not_checked(self) -> None:
        home = _ln_fixtures.temp_home(self)
        family = getattr(
            socket, "AF_UNIX"
        )  # absent on Windows, where this test cannot run
        with socket.socket(family) as sock, self.assertRaises(OSError):
            sock.connect(str(home / "none.sock"))


class FakeFetchTest(unittest.TestCase):
    def test_answers_records_and_raises(self) -> None:
        fake = _ln_fixtures.FakeFetch({"u": b"x", "e": ValueError("boom")})
        self.assertEqual(fake("u", 1.0), b"x")
        with self.assertRaises(ValueError):
            fake("e", 1.0)
        with self.assertRaises(AssertionError):
            fake("other", 1.0)
        self.assertEqual(fake.calls, ["u", "e", "other"])
        self.assertIs(_ln_fixtures.as_fetcher(fake), fake)


class PacedTest(unittest.TestCase):
    def test_musicbrainz_waits_one_second_between_calls(self) -> None:
        clock = [100.0]
        slept: list[float] = []

        def sleep(s: float) -> None:
            slept.append(s)
            clock[0] += s

        fetch = ln_http.paced(
            lambda u, t: b"{}",
            clock=lambda: clock[0],
            sleep=sleep,
            last_sent=_ln_fixtures.MemoryRecord(),
        )
        fetch("https://musicbrainz.org/ws/2/a", 1.0)
        clock[0] += 0.25
        fetch("https://musicbrainz.org/ws/2/b", 1.0)
        fetch("https://en.wikipedia.org/w/api.php", 1.0)  # other hosts never wait
        self.assertEqual(slept, [0.75])

    def test_no_wait_once_the_interval_has_passed(self) -> None:
        clock = [0.0]
        slept: list[float] = []
        fetch = ln_http.paced(
            lambda u, t: b"",
            clock=lambda: clock[0],
            sleep=slept.append,
            last_sent=_ln_fixtures.MemoryRecord(),
        )
        fetch("https://musicbrainz.org/a", 1.0)
        clock[0] += 5
        fetch("https://musicbrainz.org/b", 1.0)
        self.assertEqual(slept, [])


class RefusalTest(unittest.TestCase):
    def test_musicbrainz_503_is_a_refusal_naming_l4(self) -> None:
        def fetch(url: str, timeout: float) -> bytes:
            raise urllib.error.HTTPError(url, 503, "busy", Message(), None)

        with self.assertRaises(ln_http.FetchFailed) as caught:
            ln_http.get_json(fetch, "https://musicbrainz.org/ws/2/artist?query=x")
        self.assertTrue(caught.exception.refused)
        self.assertEqual(caught.exception.status, 503)
        self.assertIn("contact in the User-Agent", str(caught.exception))
        self.assertNotIn("query=", str(caught.exception))

    def test_a_404_is_not_a_refusal(self) -> None:
        error = urllib.error.HTTPError("u", 404, "no", Message(), None)
        with self.assertRaises(ln_http.FetchFailed) as caught:
            ln_http.get_bytes(raising(error), "https://en.wikipedia.org/w/x")
        self.assertFalse(caught.exception.refused)
        self.assertNotIn("contact in the User-Agent", str(caught.exception))

    def test_a_403_from_another_host_is_not_a_refusal(self) -> None:
        error = urllib.error.HTTPError("u", 403, "no", Message(), None)
        with self.assertRaises(ln_http.FetchFailed) as caught:
            ln_http.get_bytes(raising(error), "https://example.org/x")
        self.assertFalse(caught.exception.refused)

    def test_wikimedia_subdomains_and_wikidata_count(self) -> None:
        for host in ("upload.wikimedia.org", "en.wikipedia.org", "www.wikidata.org"):
            error = urllib.error.HTTPError("u", 429, "slow", Message(), None)
            with self.assertRaises(ln_http.FetchFailed) as caught:
                ln_http.get_bytes(raising(error), f"https://{host}/p")
            self.assertTrue(caught.exception.refused, host)


class WrappingTest(unittest.TestCase):
    def test_other_errors_become_fetch_failed(self) -> None:
        for error in (
            urllib.error.URLError("down"),
            TimeoutError("slow"),
            ValueError("https only"),
            OSError("reset"),
            http.client.IncompleteRead(b""),
            http.client.BadStatusLine("x"),
        ):
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(ln_http.FetchFailed) as caught:
                    ln_http.get_bytes(
                        raising(error), "https://example.org/a/b?secret=1"
                    )
                self.assertIsNone(caught.exception.status)
                self.assertFalse(caught.exception.refused)
                self.assertIn("example.org/a/b", str(caught.exception))
                self.assertNotIn("secret", str(caught.exception))

    def test_a_url_without_a_host_is_still_wrapped(self) -> None:
        with self.assertRaises(ln_http.FetchFailed) as caught:
            ln_http.get_bytes(raising(OSError()), "not a url")
        self.assertIn("unknown host", str(caught.exception))

    def test_get_bytes_returns_the_body(self) -> None:
        self.assertEqual(
            ln_http.get_bytes(lambda u, t: b"abc", "https://e.org/"), b"abc"
        )

    def test_get_json_parses(self) -> None:
        self.assertEqual(
            ln_http.get_json(lambda u, t: b'{"a": 1}', "https://e.org/"), {"a": 1}
        )

    def test_bad_json_is_fetch_failed(self) -> None:
        with self.assertRaises(ln_http.FetchFailed):
            ln_http.get_json(lambda u, t: b"<html>", "https://e.org/p?x=1")
        with self.assertRaises(ln_http.FetchFailed):
            ln_http.get_json(lambda u, t: b"\xff\xfe", "https://e.org/p")


class UserAgentTest(unittest.TestCase):
    def test_version_comes_from_the_pyproject(self) -> None:
        pyproject = PROJECT / "pyproject.toml"
        version = tomllib.loads(pyproject.read_text())["project"]["version"]
        self.assertEqual(
            ln_http.user_agent(pyproject), f"listensmith-linernotes/{version}"
        )

    def test_an_unreadable_or_versionless_pyproject_is_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "pyproject.toml"
            for text in ("[project\n", "[project]\n", None):
                with self.subTest(text=text):
                    if text is None:
                        bad.unlink()
                    else:
                        bad.write_text(text, encoding="utf-8", newline="\n")
                    self.assertEqual(
                        ln_http.user_agent(bad), "listensmith-linernotes/unknown"
                    )

    def test_the_version_is_the_contracts_one_reader(self) -> None:
        pyproject = PROJECT / "pyproject.toml"
        with mock.patch.object(
            contract, "project_version", return_value="9.9.9-reader"
        ) as reader:
            agent = ln_http.user_agent(pyproject)
        self.assertEqual(agent, "listensmith-linernotes/9.9.9-reader")
        reader.assert_called_once_with(pyproject)


class IsImageTest(unittest.TestCase):
    def test_each_magic(self) -> None:
        self.assertTrue(ln_http.is_image(b"\xff\xd8\xff\xe0rest"))
        self.assertTrue(ln_http.is_image(b"\x89PNG\r\n\x1a\nrest"))
        self.assertTrue(ln_http.is_image(b"RIFF\x00\x00\x00\x00WEBPVP8 "))

    def test_text_and_riff_without_webp_are_not(self) -> None:
        self.assertFalse(ln_http.is_image(b"<html>"))
        self.assertFalse(ln_http.is_image(b"RIFF\x00\x00\x00\x00WAVEfmt "))
        self.assertFalse(ln_http.is_image(b""))


class HostileBodyTest(unittest.TestCase):
    def test_deeply_nested_json_is_fetch_failed(self) -> None:
        # On the 3.12 floor this nesting raises RecursionError inside json.loads.
        with self.assertRaisesRegex(ln_http.FetchFailed, "did not answer JSON"):
            ln_http.get_json(lambda u, t: b"[" * 100000, "https://e.org/p")

    def test_a_recursion_error_while_decoding_is_fetch_failed(self) -> None:
        with (
            mock.patch.object(ln_http.json, "loads", side_effect=RecursionError),
            self.assertRaisesRegex(ln_http.FetchFailed, "did not answer JSON"),
        ):
            ln_http.get_json(lambda u, t: b"[]", "https://e.org/p")


#: A path carrying an ANSI color escape and a zero-width space.
HOSTILE_URL = "https://e.org/a\x1b[31m\u200bb" + "/c" * 100 + "?name=secret"


class HttpsHostTest(unittest.TestCase):
    """`https_host`: the host of a safe https URL with a plain DNS name, else None."""

    def test_a_plain_url_gives_its_lowercased_host(self) -> None:
        url = "https://Upload.Wikimedia.org/x.jpg"
        self.assertEqual(ln_http.https_host(url), "upload.wikimedia.org")

    def test_a_host_that_is_not_a_plain_dns_name_is_none(self) -> None:
        for url in (
            "https://evil.example\\.wikipedia.org/wiki/X",
            "https://evil.example%2f.wikipedia.org/",
            "https://evil.example\\@en.wikipedia.org/",
            "http://en.wikipedia.org/",
            "https://[",
            "https://en.wikipedia.org\t/",
            "https://\u24d4n.wikipedia.org/",
            "https://en.wikipedia.org./",
            "https://en.wikipedia.org:x/",
            "https://en.wikipedia.org:443:443/",
        ):
            with self.subTest(url=url):
                self.assertIsNone(ln_http.https_host(url))

    def test_a_numeric_port_keeps_the_host(self) -> None:
        url = "https://en.wikipedia.org:443/wiki/X"
        self.assertEqual(ln_http.https_host(url), "en.wikipedia.org")

    def test_a_non_string_is_none(self) -> None:
        self.assertIsNone(ln_http.https_host(7))


class PrintableTest(unittest.TestCase):
    def test_a_hostile_path_gives_a_capped_printable_reason(self) -> None:
        with self.assertRaises(ln_http.FetchFailed) as caught:
            ln_http.get_bytes(raising(urllib.error.URLError("x")), HOSTILE_URL)
        reason = caught.exception.reason
        where = reason.removesuffix(" could not be reached")
        self.assertTrue(reason.isascii() and reason.isprintable(), reason)
        self.assertLessEqual(len(where), ln_http.REASON_MAX)
        self.assertTrue(where.startswith("e.org/a[31mb/c") and where.endswith("..."))
        self.assertNotIn("secret", reason)

    def test_short_text_is_kept_and_long_text_is_cut_to_the_cap(self) -> None:
        self.assertEqual(ln_http.printable("e.org/p\tq\u00e9"), "e.org/pq")
        cut = ln_http.printable("x" * 200)
        self.assertEqual((len(cut), cut[-3:]), (ln_http.REASON_MAX, "..."))
        self.assertEqual(ln_http.printable("y" * ln_http.REASON_MAX), "y" * 80)


class RemoteTextTest(unittest.TestCase):
    def test_control_and_format_characters_are_dropped(self) -> None:
        text = "A\u200bB\x1b[0m\u202eC\nD\tE\u00e9"
        self.assertEqual(ln_http.remote_text(text), "AB[0mCDE\u00e9")

    def test_newlines_are_kept_only_when_asked(self) -> None:
        text = "one\u200b\ntwo\r\n"
        self.assertEqual(ln_http.remote_text(text, keep_newlines=True), "one\ntwo\n")


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
