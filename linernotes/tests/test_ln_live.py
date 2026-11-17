"""An opt-in live smoke test: one real artist and one real cover, in a temp home.

Skipped unless `LISTENSMITH_LIVE=1`. The artist and album come from the environment the
person running it sets (`LISTENSMITH_LIVE_ARTIST`, `LISTENSMITH_LIVE_ALBUM`, and optionally
`LISTENSMITH_LIVE_CATALOG_ID`), so no real name is ever committed. It lifts the suite's
network tripwire for its own body only and puts it back, sends the real User-Agent read
from the project's pyproject, and prints that User-Agent so the person running it sees
what was sent. It is run by hand, never by default; it reaches MusicBrainz, Wikidata,
Wikipedia, Wikimedia Commons and Apple.

Entry point assumptions: run with the rest of the suite, or alone.
"""

from __future__ import annotations

import os
import socket
import time
import unittest

import _ln_fixtures
import ln_artist
import ln_cache
import ln_cover
import ln_http
import ln_names
import ln_paths
from ln_types import ArtistSeed, Context, CoverRequest, Overrides

#: The switch, and the inputs, the person running it sets.
LIVE = "LISTENSMITH_LIVE"
ARTIST_VAR = "LISTENSMITH_LIVE_ARTIST"
ALBUM_VAR = "LISTENSMITH_LIVE_ALBUM"
CATALOG_VAR = "LISTENSMITH_LIVE_CATALOG_ID"


@unittest.skipUnless(os.environ.get(LIVE) == "1", f"set {LIVE}=1 to reach the network")
class LiveTest(unittest.TestCase):
    def setUp(self) -> None:
        self.artist = os.environ.get(ARTIST_VAR, "")
        self.album = os.environ.get(ALBUM_VAR, "")
        if not (self.artist and self.album):
            self.fail(f"{LIVE}=1 needs {ARTIST_VAR} and {ALBUM_VAR}")
        self.catalog_id = os.environ.get(CATALOG_VAR) or None

    def context(self, agent: str) -> Context:
        paths = ln_paths.paths_for(_ln_fixtures.temp_home(self))
        cache = ln_cache.open_cache(paths.cache_db)
        self.addCleanup(cache.close)
        fetch = ln_http.paced(
            ln_http.real_fetcher(agent),
            clock=time.time,
            sleep=time.sleep,
            last_sent=ln_http.PaceFile(lambda: paths.pace),
        )
        return Context(
            fetch=fetch,
            cache=cache,
            paths=paths,
            overrides=Overrides(artists={}, covers={}),
            now=lambda: int(time.time()),
        )

    def request(self) -> CoverRequest:
        if self.catalog_id is not None:
            key = ln_names.catalog_cover_key(self.catalog_id)
        else:
            key = ln_names.album_cover_key(self.artist, self.album)
        return CoverRequest(key, self.artist, self.album, self.catalog_id)

    def test_one_artist_and_one_cover(self) -> None:
        agent = ln_http.user_agent()
        print(f"User-Agent sent: {agent}")
        ctx = self.context(agent)
        seed = ArtistSeed(self.artist, frozenset({self.album}))
        with _ln_fixtures.tripwire_lifted():
            artist = ln_artist.fetch_artist(ctx, seed)
            cover = ln_cover.fetch_cover(ctx, self.request())
        self.assertIn(artist.state, {"sure", "review"}, artist.detail)
        self.assertEqual(cover.state, "held", cover.detail)
        self.assertTrue((ctx.paths.covers / cover.detail).is_file())


class TripwireLiftTest(unittest.TestCase):
    """The lift is for the body alone: the tripwire is back afterwards, even on an error."""

    def test_lifted_inside_and_back_afterwards(self) -> None:
        wrapped = socket.socket.connect
        with _ln_fixtures.tripwire_lifted():
            self.assertIsNot(socket.socket.connect, wrapped)
        self.assertIs(socket.socket.connect, wrapped)

    def test_back_after_an_error(self) -> None:
        wrapped = socket.create_connection
        with self.assertRaises(RuntimeError), _ln_fixtures.tripwire_lifted():
            raise RuntimeError("invented")
        self.assertIs(socket.create_connection, wrapped)
        with self.assertRaisesRegex(AssertionError, "reached the network"):
            socket.create_connection(("192.0.2.1", 443), timeout=0.01)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
