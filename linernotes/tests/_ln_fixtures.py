"""The fixtures every linernotes suite is built on: a network tripwire, a temp home, fakes.

Importing this module puts the role's `src/` on `sys.path`, imports `ln_libs` (which adds
the shared libraries, the store and `cover_art`), and installs a tripwire that makes any
connection to a non-loopback address fail the test with an `AssertionError`. Every value
here is invented: the artist, its albums and the MBIDs are fake.

Entry point assumptions: imported only, first in every suite.
"""

from __future__ import annotations

import contextlib
import socket
import sys
import tempfile
import unittest
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import ln_libs  # noqa: E402, F401 - puts the shared libraries on sys.path

#: Obviously fake MusicBrainz IDs.
MBID_1 = "00000000-0000-4000-8000-000000000001"
MBID_2 = "00000000-0000-4000-8000-000000000002"
MBID_3 = "00000000-0000-4000-8000-000000000003"
MBID_4 = "00000000-0000-4000-8000-000000000004"

#: An invented artist and the albums the listener is imagined to hold.
ARTIST = "The Paper Lanterns"
ALBUMS = frozenset({"Harbor Lights", "Night Ferry"})

#: The only hosts a test may reach.
_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
_NETWORK_MESSAGE = "linernotes test reached the network"


def _refuse_unless_loopback(host: object) -> None:
    """Raise AssertionError for any host outside the loopback set."""
    if host not in _LOOPBACK:
        raise AssertionError(_NETWORK_MESSAGE)


#: The real entry points, kept so the live test can lift the tripwire for itself alone.
_REAL_CONNECT = socket.socket.connect
_REAL_CONNECT_EX = socket.socket.connect_ex
_REAL_CREATE = socket.create_connection
_REAL_URLOPEN = urllib.request.urlopen


def _connect(self: socket.socket, address: Any) -> None:
    if self.family in (socket.AF_INET, socket.AF_INET6):
        _refuse_unless_loopback(address[0])
    return _REAL_CONNECT(self, address)


def _connect_ex(self: socket.socket, address: Any) -> int:
    if self.family in (socket.AF_INET, socket.AF_INET6):
        _refuse_unless_loopback(address[0])
    return _REAL_CONNECT_EX(self, address)


def _create_connection(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
    _refuse_unless_loopback(address[0])
    return _REAL_CREATE(address, *args, **kwargs)


def _urlopen(url: Any, *args: Any, **kwargs: Any) -> Any:
    target = url if isinstance(url, str) else url.full_url
    _refuse_unless_loopback(urllib.parse.urlsplit(target).hostname)
    return _REAL_URLOPEN(url, *args, **kwargs)


def _install_tripwire() -> None:
    """Wrap the socket and urllib entry points so a public address fails loudly."""
    socket.socket.connect = _connect  # type: ignore[method-assign,assignment]  # the tripwire's whole point
    socket.socket.connect_ex = _connect_ex  # type: ignore[method-assign,assignment]  # same
    socket.create_connection = _create_connection
    urllib.request.urlopen = _urlopen


def _remove_tripwire() -> None:
    """Put the real entry points back."""
    socket.socket.connect = _REAL_CONNECT  # type: ignore[method-assign]  # restoring the original
    socket.socket.connect_ex = _REAL_CONNECT_EX  # type: ignore[method-assign]  # same
    socket.create_connection = _REAL_CREATE
    urllib.request.urlopen = _REAL_URLOPEN


@contextlib.contextmanager
def tripwire_lifted() -> Iterator[None]:
    """The real network for the body alone; the tripwire is back afterwards, whatever happens.

    Only the opt-in live test uses it.
    """
    _remove_tripwire()
    try:
        yield
    finally:
        _install_tripwire()


_install_tripwire()


def temp_home(test: unittest.TestCase) -> Path:
    """A fresh temporary home folder, removed when `test` ends."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    return Path(folder.name)


class MemoryRecord:
    """A `LastSent` held in memory: the text last written, or None before any write."""

    def __init__(self, text: str | None = None) -> None:
        self.text = text
        self.writes: list[str] = []

    def read(self) -> str | None:
        """The text last written, or the starting text."""
        return self.text

    def write(self, text: str) -> None:
        """Keep `text` as the record, and note the write."""
        self.text = text
        self.writes.append(text)


class FakeFetch:
    """A `Fetcher` answering from a dict keyed by exact URL; an unknown URL fails the test."""

    def __init__(self, responses: dict[str, bytes | Exception]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def __call__(self, url: str, timeout: float) -> bytes:
        self.calls.append(url)
        if url not in self.responses:
            raise AssertionError(f"unexpected fetch of {url}")
        answer = self.responses[url]
        if isinstance(answer, Exception):
            raise answer
        return answer


def as_fetcher(fake: FakeFetch) -> Callable[[str, float], bytes]:
    """`fake` typed as the plain `Fetcher` callable."""
    return fake
