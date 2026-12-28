"""The fetch seam: a paced, failure-wrapping layer over the bounded HTTPS fetch.

Every network call linernotes makes goes through a `Fetcher` (`(url, timeout) -> bytes`),
so a test injects a fake and no test reaches a host. `real_fetcher` is the one real seam,
three lines over `bounded_fetch.fetch_url`. `paced` holds MusicBrainz to one request per
second across processes: before each MusicBrainz request it reads the last one's wall-clock
send time from a `LastSent` record, waits out what is left of `MUSICBRAINZ_INTERVAL_S`, and
records its own send time. `PaceFile` is that record as a file; its callers read and write
it while holding the run lock, so the processes that take the lock in turn share one clock.
A missing record means no wait; an unreadable or malformed one, or one dated in the future
(a clock stepped back), means one whole interval and never longer.

`get_bytes` and `get_json` turn every way a request can fail into one
`FetchFailed`, whose reason names the host and path but never the query string, which may
carry an artist name. The host and path are reduced to printable ASCII and capped at
`REASON_MAX` (`printable`), so a hostile URL cannot put a terminal escape into a log, a
status line or a `--session-check` line. `remote_text` strips the control and format
characters (Unicode categories Cc and Cf) from text a service sent, before it is stored or
shown.
`https_host` is the one host test for a URL linernotes keeps or downloads from.
`user_agent` takes the version from the contract's `project_version`, so a pyproject it
cannot read gives `listensmith-linernotes/unknown` rather than an exception.

Entry point assumptions: imported only; `ln_libs` is imported first by the caller so
`bounded_fetch` and the contract are on `sys.path`.
"""

from __future__ import annotations

import http.client
import json
import math
import os
import re
import stat
import unicodedata
import urllib.error
import urllib.parse
from collections.abc import Callable
from email.message import Message
from pathlib import Path
from typing import Final, Protocol

import ln_libs  # noqa: F401 - puts bounded_fetch on sys.path

import atomic_write
import bounded_fetch
import contract
import store_config

#: (url, timeout_seconds) -> response body; identical in shape to cover_art.Fetcher.
Fetcher = Callable[[str, float], bytes]

TIMEOUT_S: Final = 15.0
MUSICBRAINZ_HOST: Final = "musicbrainz.org"
MUSICBRAINZ_INTERVAL_S: Final = 1.0
#: Minimum gap between Wikimedia (Wikidata/Wikipedia/Commons) requests in one process.
WIKIMEDIA_INTERVAL_S: Final = 0.5
_WIKIMEDIA_HOSTS: Final = frozenset({"www.wikidata.org"})
_WIKIMEDIA_SUFFIXES: Final = (".wikipedia.org", ".wikimedia.org")
#: The most of a pace record `PaceFile` reads; a send time is a few dozen bytes.
PACE_MAX_BYTES: Final = 64
#: What `PaceFile.read` answers for a record it cannot read: malformed, so `paced` waits.
UNREADABLE_RECORD: Final = ""
#: How `PaceFile` opens its record: read only, never through a symlink, and never blocking
#: on a FIFO planted at the path (the regular-file check comes after the open). A platform
#: without either flag leaves it out.
_PACE_OPEN_FLAGS: Final = (
    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
)
#: HTTP statuses a service uses to say "go away" or "slow down".
REFUSAL_STATUSES: Final = frozenset({403, 429, 503})
#: Hosts whose refusal suggests a contact belongs in the User-Agent.
_REFUSING_SUFFIXES: Final = (".wikimedia.org", ".wikipedia.org")
_REFUSING_HOSTS: Final = frozenset({MUSICBRAINZ_HOST, "www.wikidata.org"})
_CONTACT_HINT: Final = "it may need a contact in the User-Agent"
#: The statuses MusicBrainz answers when it is busy or its rate limit is hit: tried again
#: in place (`paced`), and reported as busy rather than as an L4 refusal.
BUSY_STATUSES: Final = frozenset({429, 503})
#: The waits before each try again of a busy MusicBrainz request, growing, since a busy
#: spell lasts from a second to some seconds; the last busy answer then fails the item.
BUSY_RETRY_WAITS_S: Final = (2.0, 4.0, 8.0)
#: The longest wait a `Retry-After` header may set, so one answer cannot stall a pass.
RETRY_AFTER_MAX_S: Final = 30.0
BUSY_HINT: Final = "busy or rate limited; tried again later"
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

    def __init__(
        self,
        reason: str,
        *,
        status: int | None,
        refused: bool,
        rule_refused: bool = False,
    ) -> None:
        """Carry the one-line `reason`, HTTP `status`, L4 refusal flag, and rule-refusal flag."""
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.refused = refused
        self.rule_refused = rule_refused


def user_agent(
    pyproject: Path = contract.PYPROJECT, *, contact: str | None = None
) -> str:
    """`listensmith-linernotes/<version>`, with optional sanitized `contact`.

    A manifest that cannot be read gives `listensmith-linernotes/unknown`, so a broken
    pyproject costs the User-Agent its version rather than stopping the fetch.
    """
    base = f"listensmith-linernotes/{contract.project_version(pyproject)}"
    if contact is None:
        return base
    clean = printable(contact, limit=REASON_MAX).strip()
    return f"{base} ({clean})" if clean else base


def real_fetcher(
    agent: str,
    *,
    redirect_validator: Callable[[str], bool] | None = None,
) -> Fetcher:  # pragma: no cover - real network seam
    """A `Fetcher` over the hardened HTTPS fetch, sending `agent` as its User-Agent."""
    headers = {"User-Agent": agent, "Accept": _IMAGE_ACCEPT}
    return lambda url, timeout: bounded_fetch.fetch_url(
        url, timeout, headers, redirect_validator=redirect_validator
    )


def _is_musicbrainz(url: str) -> bool:
    return urllib.parse.urlsplit(url).hostname == MUSICBRAINZ_HOST


def _is_wikimedia(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname
    return host is not None and (
        host in _WIKIMEDIA_HOSTS or host.endswith(_WIKIMEDIA_SUFFIXES)
    )


class LastSent(Protocol):
    """The time of the last MusicBrainz request, as text, shared by every process that paces.

    `read` answers None when nothing has been recorded; `write` must not raise.
    """

    def read(self) -> str | None:
        """The recorded send time as text, or None when there is no record."""

    def write(self, text: str) -> None:
        """Record `text` as the last send time; a failure is dropped, never raised."""


class PaceFile:
    """A `LastSent` kept in one owner-only file, located only when a request needs it.

    The location is a function, so building a fetcher reads no config and touches no file.
    """

    def __init__(self, locate: Callable[[], Path]) -> None:
        """Keep `locate`, which answers the file's path."""
        self._locate = locate

    def read(self) -> str | None:
        """The file's text; None when it is missing, `UNREADABLE_RECORD` when it cannot be read.

        Anything but a regular file at the path (a symlink, a folder, a FIFO) cannot be read.
        """
        try:
            path = self._locate()
            if not stat.S_ISREG(os.lstat(path).st_mode):
                return UNREADABLE_RECORD
            with os.fdopen(os.open(path, _PACE_OPEN_FLAGS), "rb") as handle:
                if not stat.S_ISREG(
                    os.fstat(handle.fileno()).st_mode
                ):  # pragma: no cover - TOCTOU guard
                    return UNREADABLE_RECORD
                data = handle.read(PACE_MAX_BYTES + 1)
            if len(data) > PACE_MAX_BYTES:
                return UNREADABLE_RECORD
            return data.decode("ascii")
        except FileNotFoundError:
            return None
        except (OSError, ValueError, store_config.ConfigError):
            # ValueError is the UnicodeDecodeError of a damaged file. An unreadable record
            # must neither stop the fetch nor skip the wait, so `paced` waits a full interval.
            return UNREADABLE_RECORD

    def write(self, text: str) -> None:
        """Replace the file with `text`, atomically and owner-only; a failure is dropped."""
        try:
            path = self._locate()
            atomic_write.replace_bytes(
                path, text.encode("ascii"), mode=store_config.FILE_MODE
            )
        except (OSError, store_config.ConfigError):
            # The request goes ahead regardless: this process still paces itself from
            # memory (`paced`), and the next request that writes repairs the record.
            return


def _wait_since(
    last: float, now: float, interval: float = MUSICBRAINZ_INTERVAL_S
) -> float:
    """What is left of `interval` since `last`, never below 0 nor above one interval."""
    return min(interval, max(0.0, interval - (now - last)))


def pace_wait(record: str | None, now: float) -> float:
    """The wait before a MusicBrainz request at `now`, given the last send's `record`."""
    if record is None:
        return 0.0
    try:
        last = float(record)
    except ValueError:
        return MUSICBRAINZ_INTERVAL_S
    if not math.isfinite(last):
        return MUSICBRAINZ_INTERVAL_S
    return _wait_since(last, now)


def paced(
    fetch: Fetcher,
    *,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    last_sent: LastSent,
) -> Fetcher:
    """`fetch`, but a MusicBrainz call waits until an interval has passed since the last.

    `clock` is wall-clock epoch seconds, since `last_sent` is read by other processes. The
    send time is recorded before the request goes out, so a run killed mid-request still
    leaves it for the next. This process's own last send is kept too, so it stays paced
    when the record cannot be written.

    A MusicBrainz answer in `BUSY_STATUSES` is tried again after each of
    `BUSY_RETRY_WAITS_S` (or the answer's `Retry-After`, see `busy_wait`), each try again
    paced like any request; the last busy answer is raised as it came.
    """
    mine: list[float | None] = [None]
    wiki_last: list[float | None] = [None]

    def send_musicbrainz(url: str, timeout: float) -> bytes:
        now = clock()
        wait = pace_wait(last_sent.read(), now)
        if mine[0] is not None:
            wait = max(wait, _wait_since(mine[0], now))
        if wait > 0:
            sleep(wait)
        mine[0] = clock()
        last_sent.write(repr(mine[0]))
        return fetch(url, timeout)

    def send_wikimedia(url: str, timeout: float) -> bytes:
        now = clock()
        if wiki_last[0] is not None:
            wait = _wait_since(wiki_last[0], now, WIKIMEDIA_INTERVAL_S)
            if wait > 0:
                sleep(wait)
        wiki_last[0] = clock()
        return fetch(url, timeout)

    def retry_busy(send: Fetcher, url: str, timeout: float) -> bytes:
        for scheduled in BUSY_RETRY_WAITS_S:
            try:
                return send(url, timeout)
            except urllib.error.HTTPError as error:
                if error.code not in BUSY_STATUSES:
                    raise
                pause = busy_wait(error.headers, scheduled)
                error.close()  # the busy answer's body is never read, so free its socket
            # Outside the handler, so the busy answer is not chained into the next try.
            if pause > 0:
                sleep(pause)
        return send(url, timeout)

    def paced_fetch(url: str, timeout: float) -> bytes:
        if _is_musicbrainz(url):
            return retry_busy(send_musicbrainz, url, timeout)
        if _is_wikimedia(url):
            return retry_busy(send_wikimedia, url, timeout)
        return fetch(url, timeout)

    return paced_fetch


def busy_wait(headers: Message | None, scheduled: float) -> float:
    """The wait before trying a busy answer again.

    That is its `Retry-After` in whole seconds, capped at `RETRY_AFTER_MAX_S`, else
    `scheduled` (for an HTTP date, a negative number, or anything else).
    """
    value = (headers.get("Retry-After") if headers is not None else None) or ""
    value = value.strip()
    if value.isascii() and value.isdigit():
        return min(float(value), RETRY_AFTER_MAX_S)
    return scheduled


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
    except (
        ValueError
    ):  # pragma: no cover - defensive: bounded_fetch rejects malformed ports
        return None
    return host


def _where(url: str) -> str:
    """The printable, capped host and path of `url`; never the query (it may name an artist)."""
    parts = urllib.parse.urlsplit(url)
    return printable(f"{parts.hostname or 'unknown host'}{parts.path}")


def _may_refuse(host: str | None) -> bool:
    """Whether a 403, 429 or 503 from `host` is a refusal that may want a contact."""
    return host is not None and (
        host in _REFUSING_HOSTS or host.endswith(_REFUSING_SUFFIXES)
    )


def _http_failure(url: str, status: int) -> FetchFailed:
    host = urllib.parse.urlsplit(url).hostname
    reason = f"{_where(url)} answered HTTP {status}"
    if host == MUSICBRAINZ_HOST and status in BUSY_STATUSES:
        # MusicBrainz's rate limiter and its busy spells answer these; neither is about
        # the User-Agent, so the L4 hint would send the reader the wrong way.
        return FetchFailed(f"{reason}; {BUSY_HINT}", status=status, refused=False)
    refused = status in REFUSAL_STATUSES and _may_refuse(host)
    if refused:
        reason = f"{reason}; {_CONTACT_HINT}"
    return FetchFailed(reason, status=status, refused=refused)


def get_bytes(fetch: Fetcher, url: str) -> bytes:
    """The body of `url`; every failure becomes a `FetchFailed`."""
    try:
        return fetch(url, TIMEOUT_S)
    except urllib.error.HTTPError as error:
        error.close()  # only the status is kept, so free the answer's socket now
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
            f"{_where(url)} was refused by the fetch rules",
            status=None,
            refused=False,
            rule_refused=True,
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


def image_extension(data: bytes) -> str | None:
    """The file extension (`jpg`, `png`, or `webp`) for `data`'s magic bytes, or None."""
    if data.startswith(_JPEG_MAGIC):
        return "jpg"
    if data.startswith(_PNG_MAGIC):
        return "png"
    if (
        data.startswith(_RIFF_MAGIC)
        and data[_WEBP_OFFSET : _WEBP_OFFSET + 4] == _WEBP_MAGIC
    ):
        return "webp"
    return None


def is_image(data: bytes) -> bool:
    """Whether `data` starts with a JPEG, PNG or WebP signature."""
    return image_extension(data) is not None
