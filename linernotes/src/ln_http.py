"""The fetch seam: a paced, failure-wrapping layer over the bounded HTTPS fetch.

Every network call linernotes makes goes through a `Fetcher` (`(url, timeout) -> bytes`),
so a test injects a fake and no test reaches a host. `real_fetcher` is the one real seam,
three lines over `bounded_fetch.fetch_url`. `paced` holds MusicBrainz to one request per
second. `get_bytes` and `get_json` turn every way a request can fail into one
`FetchFailed`, whose reason names the host and path but never the query string, which may
carry an artist name. The host and path are reduced to printable ASCII and capped at
`REASON_MAX` (`printable`), so a hostile URL cannot put a terminal escape into a log, a
status line or a `--session-check` line. `remote_text` strips the control and format
characters (Unicode categories Cc and Cf) from text a service sent, before it is stored or
shown.
`https_host` is the one host test for a URL linernotes keeps or downloads from.

Entry point assumptions: imported only; `ln_libs` is imported first by the caller so
`bounded_fetch` is on `sys.path`.
"""

from __future__ import annotations

import http.client
import json
import re
import tomllib
import unicodedata
import urllib.error
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Final

import ln_libs  # noqa: F401 - puts bounded_fetch on sys.path

import bounded_fetch

#: (url, timeout_seconds) -> response body; identical in shape to cover_art.Fetcher.
Fetcher = Callable[[str, float], bytes]

#: The project manifest whose version the User-Agent carries (ruling L4).
PYPROJECT: Final = Path(__file__).resolve().parents[2] / "pyproject.toml"
TIMEOUT_S: Final = 15.0
MUSICBRAINZ_HOST: Final = "musicbrainz.org"
MUSICBRAINZ_INTERVAL_S: Final = 1.0
#: HTTP statuses a service uses to say "go away" or "slow down" (ruling L4).
REFUSAL_STATUSES: Final = frozenset({403, 429, 503})
#: Hosts whose refusal suggests a contact belongs in the User-Agent (ruling L4).
_REFUSING_SUFFIXES: Final = (".wikimedia.org", ".wikipedia.org")
_REFUSING_HOSTS: Final = frozenset({MUSICBRAINZ_HOST, "www.wikidata.org"})
_L4_HINT: Final = "it may need a contact in the User-Agent (L4)"
_IMAGE_ACCEPT: Final = "application/json,image/*"
#: Magic numbers of the three image formats the role keeps.
_JPEG_MAGIC: Final = b"\xff\xd8\xff"
_PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
_RIFF_MAGIC: Final = b"RIFF"
_WEBP_MAGIC: Final = b"WEBP"
_WEBP_OFFSET: Final = 8
#: The longest host-and-path, or quoted reason, a message carries; longer is cut with "...".
REASON_MAX: Final = 80
_CUT_MARK: Final = "..."
#: The printable ASCII range `printable` keeps: space to tilde.
_FIRST_PRINTABLE: Final = " "
_LAST_PRINTABLE: Final = "~"
#: The Unicode categories `remote_text` drops: control characters and format characters
#: (zero-width spaces, bidirectional overrides and the like).
_UNSHOWN_CATEGORIES: Final = frozenset({"Cc", "Cf"})
#: A plain DNS name as `urlsplit` reports it (lowercased): labels of letters, digits and
#: hyphens joined by dots. Anything else in a host (a backslash, a percent sign, a
#: space) is a place where Python and a browser may read different hosts.
DNS_HOST: Final = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*")


class FetchFailed(Exception):
    """One failed request: `reason` is a one-line message naming the host and status."""

    def __init__(self, reason: str, *, status: int | None, refused: bool) -> None:
        """Carry the one-line `reason`, the HTTP `status` if any, and whether it was a refusal."""
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.refused = refused


def user_agent(pyproject: Path) -> str:
    """`listensmith-linernotes/<version>`, the version read from `pyproject`."""
    document = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    return f"listensmith-linernotes/{document['project']['version']}"


def real_fetcher(agent: str) -> Fetcher:  # pragma: no cover - real network seam
    """A `Fetcher` over the hardened HTTPS fetch, sending `agent` as its User-Agent."""
    headers = {"User-Agent": agent, "Accept": _IMAGE_ACCEPT}
    return lambda url, timeout: bounded_fetch.fetch_url(url, timeout, headers)


def _is_musicbrainz(url: str) -> bool:
    return urllib.parse.urlsplit(url).hostname == MUSICBRAINZ_HOST


def paced(
    fetch: Fetcher, *, clock: Callable[[], float], sleep: Callable[[float], None]
) -> Fetcher:
    """`fetch`, but a MusicBrainz call waits until a second has passed since the last."""
    last: list[float | None] = [None]

    def paced_fetch(url: str, timeout: float) -> bytes:
        if _is_musicbrainz(url):
            if last[0] is not None:
                wait = MUSICBRAINZ_INTERVAL_S - (clock() - last[0])
                if wait > 0:
                    sleep(wait)
            last[0] = clock()
        return fetch(url, timeout)

    return paced_fetch


def printable(text: str, limit: int = REASON_MAX) -> str:
    """`text` reduced to printable ASCII and capped at `limit`, ending in "..." when cut."""
    kept = "".join(c for c in text if _FIRST_PRINTABLE <= c <= _LAST_PRINTABLE)
    if len(kept) <= limit:
        return kept
    return kept[: limit - len(_CUT_MARK)] + _CUT_MARK


def remote_text(text: str, *, keep_newlines: bool = False) -> str:
    """`text` without control or format characters; newlines kept only when asked."""
    return "".join(
        c
        for c in text
        if (keep_newlines and c == "\n")
        or unicodedata.category(c) not in _UNSHOWN_CATEGORIES
    )


def https_host(url: object) -> str | None:
    r"""The host of `url` when it is safe https with a plain DNS host, else None.

    `bounded_fetch.https_url_or_none` comes first: https only, no userinfo, and nothing
    `urlsplit` cannot parse, so the split below cannot raise. Then the netloc may hold no
    backslash and the host must fully match `DNS_HOST`: `urlsplit` reads the host of
    `https://a.example\.wikipedia.org/` as ending in `.wikipedia.org`, while a browser
    turns the backslash into a slash and reads `a.example`. A port that is not one
    number (`:x`, `:443:443`) is refused too: `urlsplit` still finds the host, while a
    browser refuses the whole URL, so the link would be dead.
    """
    if not isinstance(url, str) or bounded_fetch.https_url_or_none(url) is None:
        return None
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if "\\" in parts.netloc or DNS_HOST.fullmatch(host) is None:
        return None
    try:
        _ = parts.port  # read only for the ValueError a malformed port raises
    except ValueError:
        return None
    return host


def _where(url: str) -> str:
    """The printable, capped host and path of `url`; never the query (it may name an artist)."""
    parts = urllib.parse.urlsplit(url)
    return printable(f"{parts.hostname or 'unknown host'}{parts.path}")


def _may_refuse(host: str | None) -> bool:
    """Whether a 403, 429 or 503 from `host` is a refusal in the L4 sense."""
    return host is not None and (
        host in _REFUSING_HOSTS or host.endswith(_REFUSING_SUFFIXES)
    )


def _http_failure(url: str, status: int) -> FetchFailed:
    host = urllib.parse.urlsplit(url).hostname
    refused = status in REFUSAL_STATUSES and _may_refuse(host)
    reason = f"{_where(url)} answered HTTP {status}"
    if refused:
        reason = f"{reason}; {_L4_HINT}"
    return FetchFailed(reason, status=status, refused=refused)


def get_bytes(fetch: Fetcher, url: str) -> bytes:
    """The body of `url`; every failure becomes a `FetchFailed`."""
    try:
        return fetch(url, TIMEOUT_S)
    except urllib.error.HTTPError as error:
        raise _http_failure(url, error.code) from None
    except urllib.error.URLError:
        raise FetchFailed(
            f"{_where(url)} could not be reached", status=None, refused=False
        ) from None
    except http.client.HTTPException:
        # IncompleteRead, BadStatusLine and LineTooLong are not OSErrors, so urllib does
        # not wrap them; a malformed response is still one failed request.
        raise FetchFailed(
            f"{_where(url)} sent a malformed response", status=None, refused=False
        ) from None
    except TimeoutError:
        raise FetchFailed(
            f"{_where(url)} timed out", status=None, refused=False
        ) from None
    except ValueError:
        raise FetchFailed(
            f"{_where(url)} was refused by the fetch rules", status=None, refused=False
        ) from None
    except OSError:
        raise FetchFailed(
            f"{_where(url)} failed on a network error", status=None, refused=False
        ) from None


def get_json(fetch: Fetcher, url: str) -> object:
    """The JSON `url` answers; a body that is not JSON is a `FetchFailed`."""
    body = get_bytes(fetch, url)
    try:
        return json.loads(body)
    # ValueError includes UnicodeDecodeError and JSONDecodeError; RecursionError is how the
    # 3.12 floor's decoder answers a body nested thousands of levels deep.
    except (ValueError, RecursionError):
        raise FetchFailed(
            f"{_where(url)} did not answer JSON", status=None, refused=False
        ) from None


def is_image(data: bytes) -> bool:
    """Whether `data` starts with a JPEG, PNG or WebP signature."""
    if data.startswith((_JPEG_MAGIC, _PNG_MAGIC)):
        return True
    return (
        data.startswith(_RIFF_MAGIC)
        and data[_WEBP_OFFSET : _WEBP_OFFSET + 4] == _WEBP_MAGIC
    )
