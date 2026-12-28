# listensmith import

Import historical listens from Spotify Extended Streaming History, Last.fm scrobble
archives, Apple Music Privacy Exports, and Google Takeout YouTube Music exports into the
local Listensmith store.

## Usage

```text
python listensmith.py import spotify --input PATH [--min-seconds N] [--include-podcasts] [--store PATH | --out DIR] [--dry-run]
python listensmith.py import lastfm (--input FILE | --username USER [--api-key KEY] [--from ISO] [--to ISO] [--state FILE]) [--store PATH | --out DIR] [--dry-run]
python listensmith.py import apple-music --input PATH [--store PATH | --out DIR] [--dry-run]
python listensmith.py import ytm --input PATH [--store PATH | --out DIR] [--dry-run]
```

## Shared delivery options

| Option | Required | Default | Meaning |
| --- | --- | --- | --- |
| `--store PATH` | no | configured store (`~/.local/share/listensmith/listens.sqlite3`) | Ingest directly into `PATH` in batches of at most 1000 listens. |
| `--out DIR` | no | none | Write validated `listen_type: "import"` JSON batch files atomically to `DIR` instead of ingesting. Cannot be combined with `--store`. |
| `--dry-run` | no | off | Parse and validate without touching any store or writing output files. |

## Sources

### `spotify`

Reads a Spotify Extended Streaming History `.zip`, folder, or single
`Streaming_History_Audio_*.json` file.

| Option | Required | Default | Meaning |
| --- | --- | --- | --- |
| `--input PATH` | yes | none | `.zip`, folder, or `.json` file. |
| `--min-seconds N` | no | `30` | Skip plays with `ms_played < N * 1000`. |
| `--include-podcasts` | no | off | Also import podcast episodes as `ls_media_type: "podcast"`. |

Spotify Extended Streaming History records `ms_played` without track total length.
Because `store_count` requires 4 minutes heard when track duration is absent, the
importer filters short skips at import time using `--min-seconds` and omits
`duration_played_ms` so completed shorter songs count normally.

### `lastfm`

Fetches public scrobbles via Last.fm `user.getRecentTracks` (paginated, rate-limited,
with escalating backoff and optional `--state` JSON resume checkpoint) or reads an
offline JSON file via `--input`.

| Option | Required | Default | Meaning |
| --- | --- | --- | --- |
| `--input FILE` | no | none | Offline Last.fm recent-tracks JSON file (skips network requests). |
| `--username USER` | no | none | Public Last.fm username to fetch. |
| `--api-key KEY` | no | `$LASTFM_API_KEY` | Last.fm API key for live fetch. |
| `--from ISO` | no | none | Inclusive timezone-aware ISO-8601 start timestamp. |
| `--to ISO` | no | none | Inclusive timezone-aware ISO-8601 end timestamp. |
| `--state FILE` | no | none | Atomic JSON checkpoint file to resume interrupted fetches. |

### `apple-music`

Reads an Apple Music Privacy Export `Apple Music Play Activity.csv`, folder, or `.zip`.
Filters to `PLAY_END` events and emits both `duration_ms` and `duration_played_ms` when
both are present so `store_count` applies its exact counting rule.

### `ytm`

Reads a Google Takeout `watch-history.json`, folder, or `.zip`, filtering strictly to
`header == "YouTube Music"`, stripping `"Watched "` from track titles and `" - Topic"`
from artist names.

## Deduplication

Imported records omit `ls_play_id`, so `store` derives deterministic repeat keys from
`(submission_client, listened_at, norm(artist), norm(track), norm(release))`. Re-running
the same import reports every existing listen as a repeat and stores nothing twice.

## Prerequisites and exit codes

Requires Python 3.12+ and the pinned Listensmith dependencies.

- `0`: import succeeded with zero refused batches or parse errors.
- `1`: completed with one or more parse errors or refused batches.
- `2`: invalid arguments, unreadable input/archive, or store error.

## Hand-verification samples

See [samples/README.md](samples/README.md) for runnable invented-artist inputs across
all four sources.
