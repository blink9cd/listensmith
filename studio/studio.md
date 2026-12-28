# listensmith studio

Loopback-only (`127.0.0.1`) GUI dashboard providing full GUI/CLI parity for Listensmith
history imports, smart metadata cleanup (including undoable corrections), deep-cut
discovery analytics, Last.fm enrichment & outbound bridge, friend taste-card comparison &
SVG share cards, and guided first-run setup.

## Usage

```text
python listensmith.py studio serve [--port PORT] [--store PATH] [--config-dir DIR]
python listensmith.py studio open [--port PORT] [--print-only]
python listensmith.py studio init [--store PATH] [--config-dir DIR] [--format text|json]
```

## Options

| Option | Command | Required | Default | Meaning |
| --- | --- | --- | --- | --- |
| `--port PORT` | `serve`, `open` | no | `47833` | Loopback TCP port on `127.0.0.1` (`1`–`65535`). |
| `--store PATH` | `serve`, `init` | no | configured store (`~/.local/share/listensmith/listens.sqlite3`) | Path to `listens.sqlite3`. |
| `--config-dir DIR` | `serve`, `init` | no | `~/.config/listensmith` | Config folder for the owner-only (`0600`) write token. |
| `--format` | `init` | no | `text` | Output format: `text` (Markdown) or `json`. |
| `--print-only` | `open` | no | off | Print the loopback Studio URL without opening a browser. |

## Tabs

1. **Import History** — upload Spotify, Apple Music, YouTube Music, or Last.fm exports, or fetch public Last.fm history.
2. **Metadata Cleanup** — scan for duplicate plays and noisy titles, apply undoable `store_correct` rules, and review or undo applied corrections.
3. **Discover & Deep Cuts** — explore On This Day, Forgotten Favorites, Album Sessions, and Skip Rate.
4. **Last.fm & Enrich** — refresh the local artist metadata cache, inspect offline obscurity & genre stats, and run the optional Last.fm / ListenBrainz bridge.
5. **Compare & Share** — export `taste-card.json`, compare against a friend's taste card or public profile, and render 3x3 / 5x5 album collages and 9:16 Listening Receipts.
6. **Setup & Doctor** — inspect store health, write-token status, and detected local players, and idempotently initialize the store and `0600` write token.

> Note: **Recap** runs outside Studio — in its own native Monitor window and via `listensmith recap`.

## Security model

- Binds strictly to `127.0.0.1` (never exposed to the LAN).
- Validates `Host` against the bound loopback port, validates `Origin` (when present) against `http` + loopback + bound port, restricts `Sec-Fetch-Site` (when present) to `same-origin` or `none`, and rejects duplicate or invalid headers with HTTP `403` before reading any request body.
- Sends `X-Content-Type-Options: nosniff` and `Content-Security-Policy` (`script-src 'self'`, serving JS from `/studio.js`; `sandbox` on SVG responses).
- Rejects any non-empty `Transfer-Encoding` (`411`), rejects truncated request bodies (`400`), and enforces a 64 MiB body cap (`413` on oversize uploads).
- Serves a self-contained HTML/CSS/JS app with zero external network requests.

## Prerequisites and exit codes

Requires Python 3.12+ and the pinned Listensmith dependencies.

- `0`: server exited cleanly or URL opened/printed.
- `2`: invalid arguments, config/store error, or bind error.

## Hand-verification

See [samples/README.md](samples/README.md).
