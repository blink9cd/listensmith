# listensmith insights

Local metadata cleanup suggestions and deep-cut listening analytics from `listens.sqlite3`.
Runs completely offline with zero external network calls.

## Usage

```text
python listensmith.py insights cleanup [--store PATH] [--window-seconds N] [--apply] [--format text|json] [--out PATH]
python listensmith.py insights on-this-day [--store PATH] [--date YYYY-MM-DD] [--top N] [--include-target-year] [--format text|json] [--out PATH]
python listensmith.py insights forgotten [--store PATH] [--date YYYY-MM-DD] [--quiet-days N] [--min-plays N] [--top N] [--format text|json] [--out PATH]
python listensmith.py insights albums [--store PATH] [--min-tracks N] [--max-gap-minutes N] [--top N] [--format text|json] [--out PATH]
python listensmith.py insights skips [--store PATH] [--min-attempts N] [--top N] [--format text|json] [--out PATH]
```

## Shared options

| Option | Required | Default | Meaning |
| --- | --- | --- | --- |
| `--store PATH` | no | configured store (`~/.local/share/listensmith/listens.sqlite3`) | Path to `listens.sqlite3`. |
| `--format` | no | `text` | Output format: `text` (Markdown) or `json`. |
| `--out PATH` | no | stdout | Write output atomically to `PATH`. |

## Command options

| Option | Command | Required | Default | Meaning |
| --- | --- | --- | --- | --- |
| `--window-seconds N` | `cleanup` | no | `120` | Maximum seconds between cross-player plays to treat as duplicates. |
| `--apply` | `cleanup` | no | off | Apply suggested corrections to the store as undoable `store_correct` rows. |
| `--date YYYY-MM-DD` | `on-this-day`, `forgotten` | no | today UTC | Target or reference calendar date. |
| `--top N` | `on-this-day`, `forgotten`, `albums`, `skips` | no | `5` (`on-this-day`), `10` (others) | Maximum entries per ranked list (`>= 1`). |
| `--include-target-year` | `on-this-day` | no | off | Include plays from the target year itself alongside prior years. |
| `--quiet-days N` | `forgotten` | no | `365` | Minimum days since last play (`>= 1`). |
| `--min-plays N` | `forgotten` | no | `10` | Minimum lifetime counted plays (`>= 1`). |
| `--min-tracks N` | `albums` | no | `4` | Minimum distinct tracks from one album in a qualifying session (`>= 2`). |
| `--max-gap-minutes N` | `albums` | no | `15` | Maximum gap in minutes between consecutive tracks in one session (`>= 1`). |
| `--min-attempts N` | `skips` | no | `3` | Minimum measured attempts to include a track or artist (`>= 1`). |

## Commands

### `cleanup`

Scans counted plays for metadata splits and cross-player duplicates, proposing undoable
`store_correct` amend/ignore rules without ever mutating raw submissions:

- **Remaster / edition splits:** strips trailing tags like `(2011 Remaster)`,
  `[Deluxe Edition]`, and `- 2015 Remastered` on tracks and albums (`amend`).
- **Featured-artist splits:** strips trailing `feat.` / `ft.` / `featuring` clauses when
  the primary artist already appears in the store (`amend`).
- **Cross-player duplicates:** detects identical normalized `(artist, track)` plays from
  different `submission_client`s within `--window-seconds` (default `120`), preferring
  native adapters over `listensmith_import_*` (`ignore`).

Preview is read-only by default. Pass `--apply` to record undoable `store_correct` rows.

### `on-this-day`

Groups counted plays matching `--date`'s calendar month and day across prior years
(add `--include-target-year` to include the target year itself), showing top artists and
tracks per year.

### `forgotten`

Finds artists and albums with at least `--min-plays` (default `10`) lifetime counted plays
whose most recent play was at least `--quiet-days` (default `365`) days before `--date`.

### `albums`

Measures full-album listening sessions vs. single-track/shuffle plays. Consecutive counted
plays of the same normalized `(artist, album)` separated by at most `--max-gap-minutes`
(default `15`) qualify as a session when at least `--min-tracks` (default `4`) distinct
tracks are played.

### `skips`

Computes overall, per-track, and per-artist skip rates using plays where local adapters
captured `heard_ms`, comparing completed plays against plays abandoned below `store_count`'s
counting threshold.

## Prerequisites and exit codes

Requires Python 3.12+ and an existing `listensmith` store database.

- `0`: report written (and all `--apply` corrections succeeded).
- `1`: empty result set or partial `--apply` refusal.
- `2`: invalid arguments or unreadable/wrong-schema store.

## Hand-verification samples

See [samples/README.md](samples/README.md) for a runnable invented-artist sample dataset.
