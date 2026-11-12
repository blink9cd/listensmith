"""Run `store.main` against a fake host: the CLI suites' one entry.

`run_cli` patches `store.real_host` to hand back a kit's host, so every command runs on
the kit's temporary home, fake launchd and fake git, and captures what argparse itself
prints. `hold_listen` puts one invented listen in the kit's store, for `correct`.

Entry point assumptions: imported only, after `_store_fixtures`.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import store  # noqa: E402 - the subject: the store's command line
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_db  # noqa: E402 - on sys.path once the fixtures are imported
import store_ingest  # noqa: E402 - on sys.path once the fixtures are imported


@dataclasses.dataclass(frozen=True)
class Ran:
    """One command's exit code and everything it printed."""

    code: int
    out: str
    err: str


def run_cli(kit: kits.Kit, *argv: str) -> Ran:
    """Run `store.main(argv)` on `kit`'s host; argparse's own output is captured too."""
    stdout, stderr = io.StringIO(), io.StringIO()
    with (
        mock.patch.object(store, "real_host", return_value=kit.host),
        mock.patch.object(store.stdio_utf8, "force_utf8_streams"),
        contextlib.redirect_stdout(stdout),
        contextlib.redirect_stderr(stderr),
    ):
        try:
            code = store.main(list(argv), prog="listensmith store")
        except SystemExit as stop:
            code = int(stop.code or 0)
    return Ran(
        code,
        kit.out.getvalue() + stdout.getvalue(),
        kit.err.getvalue() + stderr.getvalue(),
    )


def write_config(kit: kits.Kit, **paths: Path | None) -> store_config.StoreConfig:
    """Write the kit's default config on a free port, with any paths in `paths` set."""
    config = dataclasses.replace(kits.default_config(kit), port=kits.free_user_port())
    if "export_destination" in paths:
        config = dataclasses.replace(
            config, export_destination=paths["export_destination"]
        )
    store_config.write_config(kit.home, config)
    return config


def write_relay_port(kit: kits.Kit, port: int) -> None:
    """Write a relay config in `kit`'s home naming `port`, as the relay's install does."""
    relay = store_config.config_path(kit.home).parent / store_config.RELAY_CONFIG_NAME
    relay.parent.mkdir(parents=True, exist_ok=True)
    relay.write_text(f"port = {port}\n", encoding="utf-8", newline="\n")


def hold_listen(config: store_config.StoreConfig, *, play_id: str) -> None:
    """Store one invented listen with `play_id` in `config`'s database."""
    conn = store_db.open_store(store_config.database_path(config))
    try:
        body = fixtures.record(fixtures.listen(play_id=play_id))
        result = store_ingest.ingest(
            conn, body, now=fixtures.NOW, registry=fixtures.REGISTRY
        )
        assert result.accepted == 1, result
    finally:
        conn.close()
