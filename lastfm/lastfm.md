# listensmith lastfm

Optional read-only Last.fm enrichment cache, offline obscurity/genre analytics, and
outbound scrobbler bridge (Last.fm + ListenBrainz).

## Usage

```text
python listensmith.py lastfm enrich [--store PATH] [--cache PATH] [--api-key KEY] [--max-artists N] [--ttl-days N] [--format text|json]
python listensmith.py lastfm stats [--store PATH] [--cache PATH] [--top N] [--format text|json] [--out PATH]
python listensmith.py lastfm bridge [--store PATH] [--state PATH] [--api-key KEY] [--api-secret SECRET] [--session-key KEY] [--lb-token TOKEN] [--since ISO] [--dry-run] [--format text|json]
```

## Options

| Option | Command | Required | Default | Meaning |
| --- | --- | --- | --- | --- |
| `--store PATH` | `enrich`, `stats`, `bridge` | no | configured store (`~/.local/share/listensmith/listens.sqlite3`) | Path to `listens.sqlite3`. |
| `--cache PATH` | `enrich`, `stats` | no | `enrichment.sqlite3` beside `--store` | Local SQLite cache for artist listener counts, playcounts, and crowd tags. |
| `--state PATH` | `bridge` | no | `bridge_state.json` beside `--store` | Atomic (`0600`) high-water cursor and retry queue for outbound scrobbling. |
| `--api-key KEY` | `enrich`, `bridge` | no | `$LASTFM_API_KEY` | Last.fm API key. |
| `--api-secret SECRET` | `bridge` | no | `$LASTFM_API_SECRET` | Last.fm shared secret (for `api_sig`). |
| `--session-key KEY` | `bridge` | no | `$LASTFM_SESSION_KEY` | Last.fm user session key. |
| `--lb-token TOKEN` | `bridge` | no | `$LISTENBRAINZ_TOKEN` | ListenBrainz user token. |
| `--max-artists N` | `enrich` | no | `100` | Maximum top artists to check (`>= 1`). |
| `--ttl-days N` | `enrich` | no | `30` | Skip cached artists refreshed within `N` days (`>= 1`). |
| `--top N` | `stats` | no | `10` | Entries per ranked list (`>= 1`). |
| `--since ISO` | `bridge` | no | none | Only bridge plays at or after this timezone-aware ISO-8601 UTC timestamp. |
| `--dry-run` | `bridge` | no | off | Report pending plays without sending requests or updating state. |
| `--format` | `enrich`, `stats`, `bridge` | no | `text` | Output format: `text` or `json`. |
| `--out PATH` | `stats` | no | stdout | Write output atomically to `PATH`. |

## Privacy and credentials

- `enrich` queries public `artist.getInfo` metadata only and never sends your listening timestamps.
- `stats` runs 100% offline against the local SQLite cache.
- Credentials are never written into `listens.sqlite3` or `enrichment.sqlite3` and are
  redacted from every error message.

## Prerequisites and exit codes

Requires Python 3.12+ and an existing `listensmith` store database.

- `0`: completed with zero failures (and at least one cached artist for `stats`).
- `1`: completed with partial fetch/bridge errors or zero cached artists for `stats`.
- `2`: invalid arguments or unreadable store.

## Hand-verification

See [samples/README.md](samples/README.md).
