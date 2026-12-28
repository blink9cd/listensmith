"""One submission body into the `NowRecord` the relay acts on, or the reasons it is refused.

A body must be UTF-8 JSON that passes the contract, checked by `contract.validate_record`
with the contract's own schemas, exactly as the store checks a body. A valid record whose
`listen_type` is not `playing_now` is refused with "listens go to the store", in the order
the store applies its own mirror rule: the contract first, then the route. Findings are
the contract's `path: message` lines; the server answers them to the client and never
writes them to a log, because they can quote client text.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import functools
import json
from typing import Final, cast

import rl_libs  # noqa: F401 - puts the contract on sys.path
import rl_types
from referencing import Registry
from referencing.jsonschema import Schema

import contract

#: The refusal of a `single` or `import` body sent to the relay.
STORE_LISTENS: Final = "listens go to the store"
#: The finding for a body that is not UTF-8 JSON.
NOT_JSON: Final = "the body must be UTF-8 JSON"
#: The one listen type the relay takes.
PLAYING_NOW: Final = "playing_now"
#: How many milliseconds make a second, for `duration_ms`.
MS_PER_SECOND: Final = 1000

Object = dict[str, object]


@functools.cache
def registry() -> Registry[Schema]:
    """The contract's schemas, loaded once per process: they never change while it runs."""
    return contract.load_registry()


def reject_constant(name: str) -> object:
    """Refuse NaN, Infinity and -Infinity, which json.loads accepts but JSON forbids.

    The contract's minimum and maximum never reject NaN, and a NaN that reached a view
    would be dumped as bare `NaN`, which the page's `JSON.parse` rejects.
    """
    raise ValueError(f"non-standard JSON constant {name}")


def decode(body: bytes) -> object | None:
    """`body` parsed as standard UTF-8 JSON, or None when it is not (`null` is refused too)."""
    try:
        return cast(
            object, json.loads(body.decode("utf-8"), parse_constant=reject_constant)
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        # ValueError covers JSONDecodeError and reject_constant; RecursionError is a
        # pathologically deep body. The store's `store_layout.decode` refuses the same
        # set.
        return None


def finding_lines(findings: list[contract.Finding]) -> list[str]:
    """The contract's findings as its own `path: message` lines."""
    return [f"{finding.path}: {finding.message}" for finding in findings]


def duration_of(info: Object) -> float | None:
    """The track's length in seconds, from `duration_ms` or `duration`, if either is set."""
    if "duration_ms" in info:
        return cast(int, info["duration_ms"]) / MS_PER_SECOND
    if "duration" in info:
        return float(cast(int, info["duration"]))
    return None


def optional_text(info: Object, key: str) -> str | None:
    """`info[key]`, a string the contract has checked, or None when absent."""
    value = info.get(key)
    return None if value is None else cast(str, value)


def optional_int(info: Object, key: str) -> int | None:
    """`info[key]` as an int, or None when absent.

    The contract's "integer" accepts a whole float such as 2021.0, which json.loads
    reads as a float, so the value is converted rather than only cast.
    """
    value = info.get(key)
    return None if value is None else int(cast(float, value))


def record_of(document: Object) -> rl_types.NowRecord:
    """The NowRecord of a `playing_now` document the contract has accepted."""
    payload = cast(list[Object], document["payload"])
    metadata = cast(Object, payload[0]["track_metadata"])
    info = cast(Object, metadata["additional_info"])
    return rl_types.NowRecord(
        player=rl_types.PlayerKey(
            cast(str, info["submission_client"]),
            cast(str, info.get("media_player", "")),
        ),
        play_id=optional_text(info, "ls_play_id"),
        state=cast(str, info["ls_state"]),
        position_s=float(cast(float, info["ls_position_seconds"])),
        measured_at=float(cast(float, info["ls_measured_at"])),
        rate=float(cast(float, info.get("ls_rate", 1.0))),
        artist=cast(str, metadata["artist_name"]),
        title=cast(str, metadata["track_name"]),
        album=optional_text(metadata, "release_name"),
        duration_s=duration_of(info),
        media_type=cast(str, info.get("ls_media_type", "music")),
        file_path=optional_text(info, "ls_file_path"),
        catalog_id=optional_text(info, "ls_catalog_id"),
        year=optional_int(info, "ls_year"),
        favorited=cast("bool | None", info.get("ls_music_favorited")),
        catalog_provider=optional_text(info, "ls_catalog_provider"),
        artwork_url=optional_text(info, "ls_artwork_url"),
    )


def parse_body(body: bytes) -> tuple[rl_types.NowRecord | None, list[str]]:
    """The record a body carries and no findings, or None and every reason it is refused."""
    document = decode(body)
    if document is None:
        return None, [NOT_JSON]
    findings = contract.validate_record(document, registry())
    if findings:
        return None, finding_lines(findings)
    valid = cast(Object, document)
    if valid["listen_type"] != PLAYING_NOW:
        return None, [STORE_LISTENS]
    return record_of(valid), []
