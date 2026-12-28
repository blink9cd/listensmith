# listensmith recap

Year-in-review and date-range listening analysis from the local listen store.

## Usage

```text
python listensmith.py recap [--store PATH] [--year YYYY] [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--format text|json|html] [--by count|time] [--top N] [--out PATH]
```

| Option | Required | Default | Meaning |
| --- | --- | --- | --- |
| `--store PATH` | no | configured store (`~/.local/share/listensmith/listens.sqlite3`) | Path to `listens.sqlite3`, opened read-only. |
| `--year YYYY` | no | all time | Calendar year to summarize (cannot be combined with `--from` or `--to`). |
| `--from YYYY-MM-DD` | no | none | Inclusive start date. |
| `--to YYYY-MM-DD` | no | none | Inclusive end date. |
| `--format` | no | `text` | Output format: `text` (Markdown), `json`, or `html` (self-contained offline report). |
| `--by` | no | `count` | Rank top artists, albums, and tracks by `count` (plays) or `time` (listening duration). |
| `--top N` | no | `10` | Entries per top list (`>= 1`). |
| `--out PATH` | no | stdout | Write output atomically to `PATH`. |

## Prerequisites

Python 3.12+ and an existing `listensmith` store database (`listens.sqlite3`). Opens the database
read-only (`store_db.open_readonly`), enforces `SCHEMA_VERSION`, and applies active
`store_correct` ignores and amends at read time.

## Exit codes

- `0`: report written.
- `1`: no listens found in the selected period.
- `2`: invalid arguments or unreadable/wrong-schema store.

## What it includes

- **Headline totals & streaks:** total listens, listening time, distinct artists/albums/tracks,
  active days, longest daily streak, busiest day, plus **Intro track** and **Closing track**.
- **Top Artist Cards:** plays, listening time, active days, first-heard date in period, top track,
  and expandable monthly **Listening Receipts** in HTML.
- **Top Albums & Top Tracks:** compilation-aware album matching (same folder or `ls_catalog_id`)
  and track matching (`ls_file_path` → `recording_mbid` → normalized names).
- **Monthly Movement & Listening Rhythm:** #1 artist and #1 track per month plus weekday and
  hour-of-day distributions.
- **Listening Persona:** deterministic, transparent label backed by exact observed ratios.
- **New Discoveries & Time Machine:** new vs. returning artists and year-over-year history when
  the store spans more than one year.
- **Sources breakdown:** per-player listening totals (`SourceSummary` in `RecapReport`)
  across text, JSON, and HTML outputs, mapping `scrobbler`, `iphone_sync`,
  `listensmith-spotify`, `listensmith-ytm-chrome`, `listensmith-windows`,
  `podcasts_adapter`, and the four `listensmith_import_*` clients to human-readable labels
  while displaying any other `submission_client` names verbatim.
- **Offline HTML:** single-file report with zero external network requests and an optional
  click-to-reveal mode for top artist cards.

## Merged iPhone plays & timed vs. untimed handling

`rc_read.read_listens` merges direct listens (`source` from `submission_client`) with
on-demand reconciled Finder-sync iPhone plays (`source="iphone_sync"`) from
`store_baselines.reconcile`.

- **Effective timestamp:** timed plays (`timed=True`) use `listened_at`; untimed plays
  (`timed=False`, `listened_at=None`) fall back to `window_end` (`0` if also `None`) for
  ordering, date-range filtering, monthly eras, yearly history, and new vs. returning
  artist checks.
- **Untimed exclusions:** untimed plays contribute to totals, distinct counts, top lists,
  monthly eras, yearly history, discoveries, and **Sources**, and are excluded from
  weekday/hour rhythm, `active_days`, `longest_streak_days`, `busiest_day`, `intro_track`,
  `closing_track`, and `ArtistCard.distinct_days` / `first_heard_date` so timestamps are
  never fabricated.
- **Untimed-only periods or artists:** `busiest_day`, `intro_track`, `closing_track`, and
  `ArtistCard.first_heard_date` are `None` when no timed plays exist in that scope (omitted
  or shown as `—` in text/HTML).
