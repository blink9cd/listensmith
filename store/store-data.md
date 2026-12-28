# The listen store: data model, corrections, and counting

Part of the listen store's companion, [store.md](store.md), which covers the commands,
install, and status. This page holds what the database keeps, how a correction reads over
it, and how plays are counted.

## Data model

### Truth and derived tables

The database holds two groups of tables.

The **truth tables** hold what was received or decided, and nothing rewrites them
except to stamp a correction undone:

| Table | Holds |
| --- | --- |
| `submissions` | each accepted request body, byte for byte, with the time it arrived |
| `corrections` | the user's ignore and amend decisions, each undoable |
| `baselines` | each loaded play-count baseline file, byte for byte, keyed by its SHA-256 |

The **derived tables** are an index filled from `submissions` alone:

| Table | Holds |
| --- | --- |
| `listens` | one row per listen key, with the searchable columns (artist, title, time, media type, source, length, and time heard) |
| `conflicts` | each later claim on a held key whose content differs |

Because the index is derived, `rebuild_derived` can drop both tables and refill them by
indexing every submission in `id` order, and it lands on the same rows every time. That is
what lets a schema change, or a damaged index, be fixed without touching what was received.
Two columns have defaults: `media_type` is `music` when a listen carries no
`ls_media_type`, and each duration is stored in milliseconds whether the
listen sent milliseconds or seconds.

### Listen keys and first-wins

A native listen is identified by its key: `submission_client`, `ls_play_id`, and
`ls_piece` (an absent `ls_piece` reads as 1, the contract's default). A foreign
ListenBrainz listen without `ls_play_id` resolves its client from `submission_client`,
then `media_player`, else `"unknown"`, derives a deterministic `derived:<sha256[:32]>`
play ID from `(client, listened_at, norm(artist), norm(track), norm(release))`, and
uses piece 1. Its `heard_ms` column is `NULL` when neither `duration_played_ms` nor
`duration_played` is present, and its `submissions.body` is kept byte for byte.

The store also refuses, after the contract's own check, any integer it would bind that
SQLite cannot hold: `listened_at`, `ls_piece`, and each duration must be a whole JSON
integer, never a float, within signed 64 bits once seconds are scaled to milliseconds.
The contract bounds these fields far inside 64 bits, and the store's check stays as a
backstop: it still refuses a whole-valued float the contract's integer type
accepts, such as `1793000000.0`, and any value from a client that skipped the contract.
A body holding `NaN` or `Infinity`, which Python's JSON parser accepts but JSON forbids,
is refused as not JSON. Each finding names the field's path and a fixed reason, never the value.

The first submission to claim a key wins its `listens` row. A later listen with the same
key is compared by its canonical JSON (sorted keys, no spacing) with the held listen and
with every conflict already listed for that key:

- text equal to any of them is a **repeat**, and the index ignores it. A resent or
  restored conflict is therefore a repeat too: it is listed once, not
  once per resend;
- other text is a **conflict**: its submission is still stored, and a `conflicts` row
  names the submission, the payload index, and the key, so the difference can be shown and
  settled later. The held listen keeps its row.

`ingest` classifies each entry against the store and against the entries before it in
the same body, so a body that repeats or contradicts itself is counted the same way a
rebuild would index it.

### Why a repeat stores nothing

A client writes each play to a local queue before sending it and resends the queue until
the store confirms, so the same listen can arrive many times. A body holding at
least one new listen or one conflict is stored, and indexed; a body of repeats only stores
nothing at all and reports its repeat count. Storing those bodies would grow the truth
table with copies that add nothing a rebuild could use, and would make a resend look like
new history.

### The version step

The schema's version is SQLite's `user_version`, and `SCHEMA_VERSION` is the one this
code writes. `open_store` reads it on every open:

- **the same version** opens the store as it is;
- **a lower version, 0 included**, runs one `BEGIN IMMEDIATE` transaction that creates any
  missing truth table, drops and recreates the derived tables, refills them with
  `rebuild_derived`, and sets the version. A new store takes this path from nothing. A
  failure rolls the whole step back, so a store is never left half migrated;
- **a higher version** is refused with a `StoreError` naming both versions, because an
  older listensmith cannot know what a newer one's tables mean.

Every connection runs in WAL mode with foreign keys on and a busy timeout of
`BUSY_TIMEOUT_MS`, and `connect` reads each setting back, refusing the store when one did
not take. The store's folder is created owner-only, with `FOLDER_MODE` (in
`src/store_config.py`), when absent, and one already there keeps its mode.
`BUSY_TIMEOUT_MS` is in `src/store_db.py`. No error message carries a listen's
content: findings name a path and a fixed reason, and store errors name settings and
versions.

## Corrections

A correction is the user's "ignore listen X" or "read listen X as Y". It is a
row in the `corrections` truth table, never an edit: the submission stays byte for byte as
received, and every view reads the correction over it when asked. `store_correct` makes,
undoes, and lists them.

- **One active correction per play.** A correction names a play by its
  `submission_client` and play ID, so it covers every piece of that play. Making a new one
  stamps the active one's `undone_at` and inserts the new one in a single `BEGIN IMMEDIATE`
  transaction, so a play never has two active corrections. Every correction, active or
  undone, stays listed.
- **Undo restores the original.** `undo_correction` stamps a correction's `undone_at`, and
  the play then reads as received. Undoing does not revive the correction it superseded. An
  unknown ID, or one already undone, is refused.
- **What an amend may set.** `artist_name`, `track_name`, `release_name`, and keys of
  `additional_info`. Top-level fields are replaced, `additional_info` keys are merged, and a
  `null` removes an optional key. The keys that identify a listen (`submission_client`,
  `submission_client_version`, `ls_play_id`, and `ls_piece`) and `listened_at` can never be
  amended, because the repeat key and a play's start depend on them.
- **Durations cannot be amended.** `duration`, `duration_ms`, `duration_played`, and
  `duration_played_ms` are refused at the top level and inside `additional_info`. Heard
  time and length are measurements of each piece, while an amend covers the
  whole play: one amended heard time would be copied into every piece and summed, and an
  amended seconds key would be hidden by a milliseconds key a piece already carries.
- **An amend must leave every piece valid.** Each piece held when the correction is made,
  read through the amend, is checked as a `single` record against the contract, inside the
  same transaction that writes the correction. The first failure refuses the correction
  and stores nothing. The error names the piece and the field's path; the contract's
  findings ride on the error for the caller to show, and are never logged, because a
  finding's message can quote a value. A piece arriving later is not checked, and needs no
  check: counting never reads heard time or length through an amend, so the amend changes
  only how the play's track reads.

A correction ID is a lowercase uuid4 the caller supplies; a reused one is refused, and so
is an amend holding a key that is not a string, which JSON would otherwise turn into one.

## Counting

"Counted" is never stored. `store_count.plays` computes it each time it is
asked, so changing the counting rule changes every view with nothing to migrate.

- **Pieces make one play.** A play split by a long pause arrives as pieces
  sharing one play ID. `plays` groups the held pieces by `submission_client` and play ID,
  sums their indexed time heard, and counts the play at most once; the length is the first
  piece's indexed length. Its start, `listened_at`, is
  the first piece's, and `since` (inclusive) and `until` (exclusive) bound a play by that
  start alone, so a late second piece never moves a play into or out of a range.
- **The counting rule.** A play counts when it was heard for half the track or
  four minutes, whichever is less. A track under 30 seconds counts at 90% heard instead, so
  skits and interludes played through count; a track exactly 30 seconds long takes the
  half rule. A play with no length captured (a missing field reads as not
  captured) can only be judged by the four-minute bar. A foreign play with no heard time
  captured (`heard_ms` is `NULL`) counts.
- **Corrections apply first.** An ignored play is left out; an amended play's track is the
  first piece's `track_metadata` read through the amend, the only body `plays` parses. Heard
  time and length always come from the index, because durations cannot be amended, so a
  read never validates and never fails because of an amend. Conflicting submissions never
  reach a play, because `conflicts` rows are not in `listens`.
