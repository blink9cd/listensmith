"""Tests for image_extension, rule_refused, and redirect_validator in ln_http."""

from __future__ import annotations

import inspect
import unittest
import urllib.error
from email.message import Message

import _ln_fixtures  # noqa: F401 - puts src/ on sys.path
import ln_http


class ImageExtensionTest(unittest.TestCase):
    def test_detects_jpg_png_and_webp(self) -> None:
        self.assertEqual(ln_http.image_extension(b"\xff\xd8\xff\xe0rest"), "jpg")
        self.assertEqual(ln_http.image_extension(b"\x89PNG\r\n\x1a\nrest"), "png")
        self.assertEqual(
            ln_http.image_extension(b"RIFF\x00\x00\x00\x00WEBPVP8 "), "webp"
        )

    def test_non_images_return_none(self) -> None:
        for data in (b"", b"<html>", b"RIFF\x00\x00\x00\x00WAVEfmt ", b"RIFF\x00"):
            with self.subTest(data=data):
                self.assertIsNone(ln_http.image_extension(data))
                self.assertFalse(ln_http.is_image(data))


class RuleRefusedTest(unittest.TestCase):
    def test_value_error_sets_rule_refused_true(self) -> None:
        def refuse(_url: str, _timeout: float) -> bytes:
            raise ValueError("refusing redirect")

        with self.assertRaises(ln_http.FetchFailed) as caught:
            ln_http.get_bytes(refuse, "https://i.scdn.co/image/abc")
        self.assertTrue(caught.exception.rule_refused)
        self.assertIsNone(caught.exception.status)

    def test_network_and_http_errors_leave_rule_refused_false(self) -> None:
        errors: tuple[Exception, ...] = (
            OSError("reset"),
            TimeoutError("slow"),
            urllib.error.URLError("down"),
            urllib.error.HTTPError("u", 404, "no", Message(), None),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__):

                def fail(_url: str, _timeout: float, err: Exception = error) -> bytes:
                    raise err

                with self.assertRaises(ln_http.FetchFailed) as caught:
                    ln_http.get_bytes(fail, "https://i.scdn.co/image/abc")
                self.assertFalse(caught.exception.rule_refused)


class RealFetcherSignatureTest(unittest.TestCase):
    def test_real_fetcher_accepts_redirect_validator(self) -> None:
        params = inspect.signature(ln_http.real_fetcher).parameters
        self.assertIn("redirect_validator", params)
        self.assertIsNone(params["redirect_validator"].default)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
