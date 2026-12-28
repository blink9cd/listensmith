"""Build an invented sample store and run `listensmith recap` in text, JSON, and HTML."""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

_RECAP_DIR: Final = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_RECAP_DIR))

import recap  # noqa: E402 - follows sys.path bootstrap above
import contract  # noqa: E402
import help_formatter  # noqa: E402
import stdio_utf8  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402

_NOW: Final = 1_800_000_000


def _listen(
    serial: int, artist: str, track: str, album: str, at: int, path: str
) -> dict[str, object]:
    """One invented contract-valid listen record."""
    return {
        "listened_at": at,
        "track_metadata": {
            "artist_name": artist,
            "track_name": track,
            "release_name": album,
            "additional_info": {
                "submission_client": "scrobbler",
                "submission_client_version": "0.1.0",
                "duration_played": 210,
                "ls_play_id": f"{serial:08x}-0000-4000-8000-000000000000",
                "ls_piece": 1,
                "ls_source": "local_file",
                "ls_file_path": path,
            },
        },
    }


def build_sample_store(db_path: Path) -> None:
    """Create an invented sample `listens.sqlite3` at `db_path`."""
    conn = store_db.open_store(db_path)
    try:
        base = int(datetime.datetime(2026, 1, 10, 14, tzinfo=datetime.UTC).timestamp())
        payload = [
            _listen(
                1,
                "The Paper Lanterns",
                "Harbor Bells",
                "Saltwater Almanac",
                base,
                "/m/a/01.mp3",
            ),
            _listen(
                2,
                "The Paper Lanterns",
                "Harbor Bells",
                "Saltwater Almanac",
                base + 86400,
                "/m/a/01.mp3",
            ),
            _listen(
                3,
                "Ghost Choir",
                "Quiet Engines",
                "Night Transit",
                base + 2 * 86400,
                "/m/b/01.mp3",
            ),
        ]
        body = json.dumps({"listen_type": "import", "payload": payload}).encode("utf-8")
        store_ingest.ingest(conn, body, now=_NOW, registry=contract.load_registry())
    finally:
        conn.close()


def _parser(prog: str | None) -> argparse.ArgumentParser:
    """Named-options parser for the recap sample generator."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog or Path(__file__).name,
        description="Build an invented sample store and generate text, JSON, and HTML recap outputs.",
        epilog="Prerequisites: Python >= 3.12 with listensmith dependencies installed. Exit codes: 0 ok · 2 error.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="Directory to write sample store and recap outputs.",
    )
    return parser


def main(argv: Sequence[str] | None = None, *, prog: str | None = None) -> int:
    """Generate the sample store and run recap in all three formats."""
    args = _parser(prog).parse_args(argv)
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "sample_listens.sqlite3"
    build_sample_store(db_path)
    for fmt, ext in (("text", "md"), ("json", "json"), ("html", "html")):
        code = recap.main(
            [
                "--store",
                str(db_path),
                "--year",
                "2026",
                "--format",
                fmt,
                "--out",
                str(out_dir / f"recap.{ext}"),
            ]
        )
        if code != 0:  # pragma: no cover - sample store is always non-empty
            return code
    return 0


if __name__ == "__main__":  # pragma: no cover - direct CLI entry point
    raise SystemExit(main())
