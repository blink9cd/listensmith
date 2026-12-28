"""Bounded reading for mutagen: a capped file view, and a `zlib` whose inflate is capped.

mutagen reads a tag's parts whole by the sizes the file declares, and inflates a
compressed ID3 frame whole with `zlib.decompress`, so a hostile file could make it
allocate any size. `CappedReader` is the file mutagen reads through: it refuses one read
over its per-read cap and any read past its per-file budget, and asks the file for no
more than the file holds, so a declared size alone never allocates. Its `inflate`
charges what counting a frame inflated to the same budget, before keeping it and even
when the frame then fails, so one file's frames are charged at most its budget and
inflate about twice that in all. `BoundedZlib` is
the `zlib` `rl_tags` puts in mutagen's ID3 frame module; while a thread parses a file
inside `reading(reader)`, its frames inflate through that reader.

The caps themselves belong to `rl_tags`, which passes them in at each read, so they are
read at call time. A refusal raises `ReadOverCap` and marks the reader `refused`, so the
caller can tell it from a malformed file even when mutagen wraps or swallows the error.

Entry point assumptions: imported only, with `src/` on `sys.path`; no side effects.
"""

from __future__ import annotations

import errno
import os
import threading
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, BinaryIO, Final, NoReturn

#: How much inflated output is counted at a time before a frame is inflated for keeps.
INFLATE_CHUNK_BYTES: Final = 64 * 1024


class ReadOverCap(OSError):
    """A read asked for more bytes than the relay lets one read, or one file, take."""


def over_cap_error() -> ReadOverCap:
    """The refusal raised past a cap; the message names the class, not a size."""
    return ReadOverCap(errno.EFBIG, "a read over the relay's cap")


def count_inflated(data: bytes, limit: int) -> tuple[int, zlib.error | None]:
    """How many bytes the zlib stream `data` inflates to, counted up to just past `limit`.

    The output is counted `INFLATE_CHUNK_BYTES` at a time and dropped, so a stream past
    `limit` is told apart holding no more than one chunk of it, and the count stops one
    chunk past `limit`. When the stream is malformed, zlib's error comes back with the
    most it may have inflated rather than the error alone, so the work done can be
    charged: the count so far plus one chunk, since the step that failed drops whatever
    it inflated (a bad checksum fails only after the whole stream has inflated).
    """
    inflater = zlib.decompressobj()
    total = 0
    try:
        chunk = inflater.decompress(data, INFLATE_CHUNK_BYTES)
        total = len(chunk)
        while (inflater.unconsumed_tail or chunk) and total <= limit:
            chunk = inflater.decompress(inflater.unconsumed_tail, INFLATE_CHUNK_BYTES)
            total += len(chunk)
    except zlib.error as error:
        return total + INFLATE_CHUNK_BYTES, error
    return total, None


def inflate_bounded(data: bytes, limit: int) -> bytes | None:
    """The zlib stream `data` inflated, or None when it inflates past `limit` bytes.

    It is counted first (`count_inflated`), so a stream past `limit` is refused without
    being held, then inflated by `zlib.decompress` itself, so a stream that is not whole
    raises `zlib.error` as before and mutagen's own fallbacks for a malformed frame
    still run. The length is checked again after: once the input is all taken, zlib can
    still hold a few bytes of output the count did not see.
    """
    counted, error = count_inflated(data, limit)
    if error is not None:
        raise error  # first: a failed count's total is only an upper bound
    if counted > limit:
        return None
    inflated = zlib.decompress(data)
    return inflated if len(inflated) <= limit else None


class CappedReader:
    """A read-only view of an open file for mutagen, refusing reads over two caps.

    One read may take at most `cap` bytes, and all the reads together at most `budget`;
    one inflated frame at most `inflate_cap`, counted against the same budget. mutagen's
    loaders call only `read`, `seek` and `tell` on a file opened for reading, and read
    `name` to pick a format by suffix. A refusal raises `ReadOverCap` before anything is
    read and sets `refused`.
    """

    def __init__(
        self, handle: BinaryIO, cap: int, budget: int, name: str, *, inflate_cap: int
    ) -> None:
        """Wrap `handle`, refusing a read over `cap` bytes or past `budget` in all."""
        self._handle = handle
        self._cap = cap
        self._budget = budget
        self._inflate_cap = inflate_cap
        self._returned = 0
        self.name = name
        self.refused = False

    def _refuse(self) -> NoReturn:
        """Record the refusal and raise it."""
        self.refused = True
        raise over_cap_error()

    def inflate(self, data: bytes) -> bytes:
        """`data` inflated, counted against the budget as if it had been read.

        Refused past the inflate cap or the budget left, whichever is smaller, without
        holding the output. What the count inflated is charged before anything else, so
        a stream that then fails (cut short, or a bad checksum) still spends its share:
        mutagen swallows a failed frame, and a tag of many could otherwise inflate
        without end. A failure is refused when its charge passes the budget, else
        raised as zlib's own error, so mutagen's fallbacks for a malformed frame run.
        Once refused, a reader refuses every inflate without counting it.
        """
        if self.refused:
            self._refuse()
        limit = min(self._inflate_cap, self._budget - self._returned)
        counted, error = count_inflated(data, limit)
        self._returned += counted
        if self._returned > self._budget or (error is None and counted > limit):
            self._refuse()
        if error is not None:
            raise error
        inflated = zlib.decompress(data)  # a stream cut short fails here, charged above
        self._returned += len(inflated) - counted  # what zlib held back from the count
        if len(inflated) > limit:
            self._refuse()
        return inflated

    def read(self, size: int | None = -1) -> bytes:
        """At most `size` bytes, or the rest of the file when `size` is None or negative.

        Refused when `size` is over the cap or would take the total past the budget,
        or when the rest of the file would: the rest is read with a bound one past the
        smaller limit, so even that never reads more.
        """
        limit = min(self._cap, self._budget - self._returned)
        if size is None or size < 0:
            want = limit + 1  # the rest, read one past the limit to tell it is over
        elif size > limit:
            self._refuse()
        else:
            want = size
        data = self._read_upto(want)
        if len(data) > limit:
            self._refuse()  # only a read to the end gets here: a sized one is within
        self._returned += len(data)
        return data

    def _read_upto(self, want: int) -> bytes:
        """Up to `want` bytes, fewer at the end of the file, in one read of what is there.

        A file object asked for `n` bytes allocates `n` before it reads, so one read of
        a size the file merely declares, or of the whole budget, would allocate it
        however short the file is. Asking for no more than the file holds past here
        allocates what is there, once, so a read peaks at about its own size. A file
        that grows meanwhile reads short, as at its end.
        """
        remaining = os.fstat(self._handle.fileno()).st_size - self._handle.tell()
        return self._handle.read(max(0, min(want, remaining)))

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        """Move to `offset` from `whence`, as the file's own `seek` does.

        Refused, unmoved, when the target lies farther past the file's end than the
        whole budget could read. mutagen skips an atom by seeking past its declared
        length, and a target that far is one a filesystem may refuse itself (ext4 fails
        it with EINVAL), which mutagen reports as a malformed file, not one over cap.
        """
        size = os.fstat(self._handle.fileno()).st_size
        bases = {os.SEEK_SET: 0, os.SEEK_CUR: self._handle.tell(), os.SEEK_END: size}
        # An unknown `whence` goes on to the file's own seek, which rejects it.
        if bases.get(whence, 0) + offset > size + self._budget:
            self._refuse()
        return self._handle.seek(offset, whence)

    def tell(self) -> int:
        """The current position in the file."""
        return self._handle.tell()


#: The reader of the file this thread is parsing, if any; reads run on several threads
#: at once, so `BoundedZlib` finds each one's budget here rather than in a global.
_READING: Final = threading.local()


@contextmanager
def reading(reader: CappedReader) -> Iterator[CappedReader]:
    """Make `reader` the one this thread's compressed frames inflate through, for the block."""
    _READING.reader = reader
    try:
        yield reader
    finally:
        _READING.reader = None


class BoundedZlib:
    """A `zlib` for mutagen's ID3 frame loader, whose `decompress` inflates within bounds.

    mutagen 1.48.1 inflates a compressed frame (v2.3 and v2.4) with `zlib.decompress`,
    which has no output bound. Here a frame inflates through the current thread's reader
    (`reading`), so it counts against that read's budget, or, outside a read, within
    `default_cap()` alone. Every other name is zlib's own.
    """

    def __init__(self, default_cap: Callable[[], int]) -> None:
        """Bound an inflate outside a read by `default_cap()`, read at each call."""
        self._default_cap = default_cap

    def decompress(self, data: bytes) -> bytes:
        """`data` inflated; `ReadOverCap` past the bound, `zlib.error` when malformed."""
        reader: CappedReader | None = getattr(_READING, "reader", None)
        if reader is not None:
            return reader.inflate(data)
        inflated = inflate_bounded(data, self._default_cap())
        if inflated is None:
            raise over_cap_error()
        return inflated

    def __getattr__(self, name: str) -> Any:
        """The attribute `name` of zlib itself (`error` and the rest), unchanged."""
        return getattr(zlib, name)
