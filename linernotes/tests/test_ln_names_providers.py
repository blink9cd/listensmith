"""Tests for provider-aware catalog cover keys in ln_names."""

from __future__ import annotations

import hashlib
import unittest

import _ln_fixtures  # noqa: F401 - puts src/ on sys.path
import ln_names


class ProviderCatalogCoverKeyTest(unittest.TestCase):
    def test_apple_and_default_provider_use_digits_only_key(self) -> None:
        self.assertEqual(ln_names.catalog_cover_key("1700000001"), "catalog-1700000001")
        self.assertEqual(
            ln_names.catalog_cover_key("1700000001", None), "catalog-1700000001"
        )
        self.assertEqual(
            ln_names.catalog_cover_key("1700000001", "apple_music"),
            "catalog-1700000001",
        )

    def test_apple_provider_refuses_non_digits(self) -> None:
        for bad in ("abc", "", "17/../x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ln_names.catalog_cover_key(bad, "apple_music")

    def test_non_apple_providers_hash_catalog_id(self) -> None:
        for provider, catalog_id in (
            ("spotify", "4uLU6hMCjMI75M1A2tKUQC"),
            ("youtube_music", "dQw4w9WgXcQ"),
        ):
            digest = hashlib.sha256(catalog_id.encode("utf-8")).hexdigest()[:16]
            expected = f"catalog-{provider}-{digest}"
            with self.subTest(provider=provider):
                self.assertEqual(
                    ln_names.catalog_cover_key(catalog_id, provider), expected
                )
                self.assertTrue(ln_names.is_cover_key(expected))

    def test_non_apple_provider_refuses_empty_id_or_unsafe_provider(self) -> None:
        with self.assertRaises(ValueError):
            ln_names.catalog_cover_key("", "spotify")
        for bad_provider in ("", "Spotify", "spot-ify", "a/b", "../x", "a b"):
            with self.subTest(provider=bad_provider), self.assertRaises(ValueError):
                ln_names.catalog_cover_key("track123", bad_provider)

    def test_is_cover_key_accepts_provider_keys_and_rejects_malformed(self) -> None:
        self.assertTrue(ln_names.is_cover_key("catalog-spotify-" + "0123456789abcdef"))
        self.assertTrue(
            ln_names.is_cover_key("catalog-youtube_music-" + "abcdef0123456789")
        )
        for bad in (
            "catalog-spotify-123",
            "catalog-spotify-" + "g" * 16,
            "catalog-Bad-" + "0" * 16,
            "catalog--0123456789abcdef",
        ):
            with self.subTest(bad=bad):
                self.assertFalse(ln_names.is_cover_key(bad))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
