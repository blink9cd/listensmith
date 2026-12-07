"""The relay server under test: bound to 127.0.0.1 on a free port, with the peer injected.

`ServerCase` builds a real relay (feed, track table, hub) over a temporary home holding one
invented album, serves the real page files from `live/`, and runs the server on a thread.
`PeerHandler` replaces each request's `client_address` with the address a test names,
so the read checks are proven without binding any interface but loopback. Every
artist, title, path, token and image is invented; the token is random per test.

Entry point assumptions: imported only, by the server suites, after `_rl_fixtures`.
"""

from __future__ import annotations

import http.client
import io
import json
import secrets
import threading
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar, Final

import _rl_fixtures
import ln_paths
import rl_events
import rl_feed
import rl_net
import rl_recent
import rl_relay
import rl_resources
import rl_server
import rl_tracks
from ln_store_read import RecentAlbum
from rl_types import Art

ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
#: The invented `.local` name the relay is configured with.
LOCAL: Final = "harbor-mac.local"
#: A home-network peer, an address inside the third RFC 1918 block (derived from `rl_net`'s
#: own network, so no address is written here), and a documentation one (RFC 5737) that
#: must refuse.
HOME_PEER: Final = str(rl_net.HOME_NETWORKS[2].network_address + 20)
OUTSIDE_PEER: Final = "203.0.113.9"
LOOPBACK: Final = "127.0.0.1"
#: How often the test server looks for its shutdown, so each test ends quickly.
POLL_S: Final = 0.02
#: How long any one request may take before the test fails.
TIMEOUT_S: Final = 10.0
LRC: Final = "[00:12.00]Lanterns <00:12.60>low\n[00:15.50]Harbor lights\n"
SAMPLE: Final = _rl_fixtures.CONTRACT_SAMPLES / "valid" / "playing-now-local-file.json"


class PeerHandler(rl_server.RelayHandler):
    """The real handler, with the peer address a test names in place of the socket's."""

    injected_peer: ClassVar[str] = LOOPBACK

    def setup(self) -> None:
        super().setup()
        self.client_address = (type(self).injected_peer, 0)


class Response:
    """One answer: its status, headers (by lower-cased name) and body."""

    def __init__(self, response: http.client.HTTPResponse) -> None:
        self.status = response.status
        self.headers = {name.lower(): value for name, value in response.getheaders()}
        self.body = response.read()

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class ServerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.root = self.home / "Music"
        self.album = self.root / ARTIST / ALBUM
        self.paths = ln_paths.paths_for(self.home)
        self.counter = 0
        self.problems: list[str] = []
        self.tracks = rl_tracks.Tracks(
            roots=[self.root],
            ln_paths=self.paths,
            mint=self.mint,
            on_problem=self.problems.append,
        )
        self.clock = _rl_fixtures.FakeClock()
        self.hub = rl_events.Hub()
        #: What the fake store read answers; an exception here is raised instead.
        self.recent_albums: Sequence[RecentAlbum] | Exception = ()
        self.recent = rl_recent.RecentTable(
            read=self.read_recent,
            roots=[self.root],
            ln_paths=self.paths,
            clock=self.clock,
            mint=self.mint,
            on_problem=self.problems.append,
        )
        self.relay = rl_relay.Relay(
            feed=rl_feed.Feed(stale_after_s=75.0, idle_after_s=300.0),
            tracks=self.tracks,
            hub=self.hub,
            worker=None,
            clock=self.clock,
            end_tolerance_s=1.0,
            recent=self.recent,
        )
        self.token = secrets.token_hex(16)
        self.log = io.StringIO()
        self.live_dir = _rl_fixtures.PROJECT / "live"
        self.static = rl_resources.load_static(self.live_dir, rl_resources.STATIC_FILES)
        self.server = self.start()

    def start(self) -> rl_server.RelayServer:
        server = rl_server.make_server(
            port=0,
            bind=LOOPBACK,
            token=self.token,
            relay=self.relay,
            local_name=LOCAL,
            static=self.static,
            log=self.log,
        )
        server.RequestHandlerClass = PeerHandler
        self.port = server.server_address[1]
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": POLL_S}, daemon=True
        )
        thread.start()
        self.addCleanup(thread.join, TIMEOUT_S)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(self.hub.close)
        return server

    def read_recent(self, _limit: int) -> Sequence[RecentAlbum]:
        """The fake store read: `recent_albums`, or raise it when it is an exception."""
        if isinstance(self.recent_albums, Exception):
            raise self.recent_albums
        return self.recent_albums

    def mint(self) -> str:
        self.counter += 1
        return f"k_{self.counter:016x}"

    def as_peer(self, address: str) -> None:
        """Make every later request arrive from `address`."""
        self.server.RequestHandlerClass = type(
            "InjectedPeer", (PeerHandler,), {"injected_peer": address}
        )

    def connect(self) -> http.client.HTTPConnection:
        connection = http.client.HTTPConnection(LOOPBACK, self.port, timeout=TIMEOUT_S)
        self.addCleanup(connection.close)
        return connection

    def call(
        self,
        method: str,
        target: str,
        *,
        host: str | None = None,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """One request with `Host` set to `host` (the loopback origin by default)."""
        connection = self.connect()
        sent = {"Host": f"{LOOPBACK}:{self.port}" if host is None else host}
        sent.update(headers or {})
        connection.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
        for name, value in sent.items():
            connection.putheader(name, value)
        if body is not None and "Content-Length" not in sent:
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body)
        return Response(connection.getresponse())

    def read(self, target: str, *, peer: str = HOME_PEER) -> Response:
        """A GET from a home-network peer naming the relay by its `.local` name."""
        self.as_peer(peer)
        return self.call("GET", target, host=f"{LOCAL}:{self.port}")

    def body(self, audio: Path | None = None, **info: object) -> bytes:
        """The contract's local-file sample, its path pointed at `audio`."""
        document = json.loads(SAMPLE.read_text(encoding="utf-8"))
        extra = document["payload"][0]["track_metadata"]["additional_info"]
        if audio is not None:
            extra["ls_file_path"] = str(audio)
        extra.update(info)
        return json.dumps(document).encode("utf-8")

    def submit(
        self, body: bytes, *, token: str | None = None, peer: str = LOOPBACK, **kw: Any
    ) -> Response:
        """A POST of `body` from `peer` with the relay's token unless one is given."""
        self.as_peer(peer)
        headers = {"Authorization": f"Token {self.token if token is None else token}"}
        headers.update(kw.pop("headers", {}))
        return self.call(
            "POST", rl_server.SUBMIT_PATH, body=body, headers=headers, **kw
        )

    def track(
        self,
        *,
        lrc: bool = True,
        art: Art | None = None,
        name: str = "03 Harbor Lights at Noon",
    ) -> Path:
        """An invented MP3 in the album, with an `.lrc` beside it unless `lrc` is False."""
        audio = _rl_fixtures.make_mp3(
            self.album / f"{name}.mp3",
            title=TITLE,
            artist=ARTIST,
            album=ALBUM,
            pictures=() if art is None else (art,),
        )
        if lrc:
            audio.with_suffix(".lrc").write_text(LRC, encoding="utf-8", newline="\n")
        return audio

    def shown_key(self, audio: Path) -> str:
        """Submit `audio` as playing and answer the key its view carries."""
        self.assertEqual(self.submit(self.body(audio)).status, 200)
        track = self.relay.current_view().track
        assert track is not None
        return track.key
