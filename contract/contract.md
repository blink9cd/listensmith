# The listensmith contract

The contract is the set of files that say what a listen record looks like and which
defaults every listensmith tool shares. It is read by listensmith's own tools, which import
`contract.py`. A client written in another language can keep a checked copy of the
schemas, defaults, and samples instead; `contract_files()` lists exactly what that copy
must hold, so a test of the copy compares against it rather than a second list.

A record is a ListenBrainz submission: `listen_type` plus a `payload` of listens. `single`
and `import` are governed by `schemas/listen.schema.json`, and `playing_now` by
`schemas/now_playing.schema.json`. Both build on `schemas/common.schema.json`.

## The ListenBrainz pin

The shapes follow ListenBrainz's published documentation, pinned to two pages as read on
2026-11-08:

- <https://listenbrainz.readthedocs.io/en/latest/users/json.html>
- <https://listenbrainz.readthedocs.io/en/latest/users/api/core.html>

The pages carry no version marker, so the date is the pin. To move it: re-read both pages,
change `common.schema.json` and the date in its `$comment` together, and bump the `1/` in
the `$id` base only for a change that makes a previously valid record invalid. A new
ceiling that refuses only values no real player produces is a fix, not a break, and does
not bump that version: the upper limit every number in the schemas carries is such a fix.

## The `ls_` keys

Every key this contract adds to `additional_info` starts with `ls_`, and the three schemas
are the authoritative list of them. Each carries a `description` naming what it means.
The Music.app fields' descriptions also carry a tag, `(tag F1)` to `(tag F4)`, naming the
group the key belongs to, which keeps related keys findable together. A list repeated
here would drift from the schemas, so this file keeps none, with one exception: the
Music.app fields below, whose table a test pins to the schema. An unprefixed key
ListenBrainz does not document passes; an undefined `ls_` key fails, which catches a
misspelling.

## The Music.app fields

The keys tagged F1 to F4 are 22 optional keys for what Music.app knows of a track. They are listed here because their names and bounds were settled as one set.
`common.schema.json` stays the authority: `tests/test_music_fields.py` reads this table and
fails unless its keys are exactly the schema's F-tagged keys, each row's type word matches
the schema's type, and each integer row's bounds equal the schema's minimum and maximum.

| Tag | Key | Type and bounds |
| --- | --- | --- |
| F1 | `ls_composer` | text |
| F1 | `ls_track_count` | integer, 1 to 9999 |
| F1 | `ls_disc_count` | integer, 1 to 999 |
| F1 | `ls_compilation` | boolean |
| F1 | `ls_bpm` | integer, 1 to 999 (Music.app's 0, meaning none, is sent as no key) |
| F1 | `ls_grouping` | text |
| F1 | `ls_work` | text |
| F1 | `ls_movement` | text, the movement's name |
| F1 | `ls_movement_number` | integer, 1 to 999 |
| F1 | `ls_movement_count` | integer, 1 to 999 |
| F2 | `ls_music_rating` | integer, 0 to 100 (Music.app's scale, 20 per star) |
| F2 | `ls_music_favorited` | boolean |
| F2 | `ls_music_disliked` | boolean |
| F2 | `ls_music_album_favorited` | boolean |
| F2 | `ls_music_album_disliked` | boolean |
| F3 | `ls_kind` | text, Music.app's kind string |
| F3 | `ls_bit_rate` | integer, 1 to 100000 kilobits per second |
| F3 | `ls_sample_rate` | integer, 1 to 1000000 hertz |
| F4 | `ls_music_date_added` | integer Unix seconds, 0 to 253402300799 |
| F4 | `ls_music_played_count` | integer, 0 to 2147483647 |
| F4 | `ls_music_skipped_count` | integer, 0 to 2147483647 |
| F4 | `ls_music_played_date` | integer Unix seconds, 0 to 253402300799 |

**The naming rule.** The `ls_music_` prefix marks Music.app's own state about the track:
its opinions (F2) and its history (F4). A plain `ls_` name is a fact about the recording
(F1, F3). So `ls_music_played_count` can never be mistaken for listensmith's own count of
the track's plays.

**The snapshot rule.** Every one of the 22 fields is read once, when the play starts, and
stored as read then. So `ls_music_played_count` and `ls_music_played_date` describe the
track before this play, because Music.app updates them only after a play finishes, and the
F2 opinions are the ones held when the play began. The keys are legal on `playing_now` as
well, since it shares the same track definition.

## Why more than the ListenBrainz minimum

ListenBrainz needs an artist, a title, and `listened_at`. This contract also requires:

- the client and its version, so a missing field reads as "not captured";
- seconds heard, because the store, not the client, decides what counts as a play;
- on `playing_now`, the player state, position, and measurement time that a display needs to
  compute the live position.

## Recognizing a repeat

A repeat is keyed on `submission_client`, `ls_play_id`, and `ls_piece`.
A listen without `ls_play_id` has no such key, so a source that cannot supply one needs its
own rule when it is added; this contract does not invent one. An absent `ls_piece` reads as
1, and `ls_play_id` is lowercase only, so a client that makes it from Swift's
`uuidString` lowercases it.

## Baseline

A baseline is a player's lifetime play counts at one moment, governed by
`schemas/baseline.schema.json` and checked by `validate_baseline()`. The format lives in the
contract so a tool outside listensmith that writes it writes against the same schema
`python listensmith.py store import` loads with. The store keeps it apart from listens and never turns a count into listens,
because a count says how often, never when.

The document carries `baseline_type` (always `play_counts`), `captured_at`, the writing
client and its version, and a non-empty list of `tracks`. Each track has its names and a
`play_count`, plus whatever the player knows of `release_name`, `duration_ms`,
`last_played_at`, and the identity keys: `ls_file_path`, `ls_persistent_id`,
`ls_catalog_id`, `recording_mbid`, and the audio-tag keys. Every identifier is optional, but
a track needs at least one of the first four besides its names, so a later match has
something to key on. A track cannot carry a listen's `ls_play_id`, `ls_source`, or
`ls_media_type`: the schema lists its keys one by one rather than borrowing a listen's.

## Findings

A finding is a slash path and a message. The message names the rule, never the record:
a failed `anyOf` of required keys reads `needs one of: ...`, any other failed choice
`matches none of the allowed forms`, a forbidden key or combination `is not allowed`, and
a whole object or array is named by its kind. When a key fails inside a branch, jsonschema
also reports the branch's keys as unevaluated; that echo is dropped whenever another
finding sits at or below its path, so each fault reads once.

## Defaults

`defaults.json` holds the two default ports and the now-playing feed's two timings: the
heartbeat while playing and the silence after which the feed is stale. The values live
only in that file; `load_defaults()` reads it and refuses a malformed copy. Only the ports
are overridden, each by a config file outside every checkout: the store's `port` replaces
`store_port`, and the relay's `port` replaces `relay_port`. No tool's config overrides the two timings; the relay reads `stale_after_seconds`
from this file. A listensmith role that overrides a port checks the result with
`check_defaults(defaults, source=...)`, so every error starts with the file the bad value
came from and names that value.

The same file holds `max_listen_size`, the per-listen limit in bytes (ListenBrainz's
`MAX_LISTEN_SIZE`), which is not a setting: no tool's config overrides it.
`load_listen_limit()` reads it, refusing a missing, non-integer, or non-positive value.
`listen_limit()` reads the shipped file's value on first use and keeps it, and the module
answers `MAX_LISTEN_SIZE` from it, which the store's and the relay's body caps are built
from. It lives in `defaults.json` rather than in `contract.py` so a client's checked copy
of the contract files carries it too. Because it is read on first
use, not at import, a malformed `defaults.json` fails only what needs the limit: the
checker exits `2` naming the file when a record holds a listen to measure, and the store
and the relay, which build their body caps from it as their modules load, fail there.

The same file holds `end_tolerance_seconds` (1.0), which is not a setting either. The relay
calls a track ended once its live position comes within that many seconds of its known
duration, and `load_end_tolerance()` reads it, refusing a missing, non-numeric, negative,
or non-finite value.

## The view the relay serves

No schema file covers the view: it is the relay's own output, never a submission, so it is
described here and in `relay/relay.md`, and `live/fixtures/views/*.json` holds one sample of
each shown case, which the relay's suite proves are its real output. Every view carries
a top-level boolean `ended`, the one end signal both views display and neither computes:

| Holds when | `ended` |
| --- | --- |
| The track's duration is known and its live position is at least the duration minus `end_tolerance_seconds` | true |
| Anything else: the duration unknown, a new track, an idle view | false |

A stop serves the idle view, `{"state":"idle","ended":false}`: the relay drops a stopped
track rather than showing it, so a served view is never `ended: true` because of a stop.

Lyrics never take part. The rule is read literally, with no earlier view needed: a first
record already within `end_tolerance_seconds` of its end starts as ended. A paused track
at its end stays ended, and a scrub back before the end clears it. The relay pushes a
fresh view at the moment `ended` turns true, not only on the next record. A client reads
a missing `ended` (an older relay) as false, and never compares the position with the
duration itself.

## The command name

`DISPATCHER_COMMAND` is `python listensmith.py`, the command a reader types from the
project's root to run a role, since installing the project installs no command. It is the
one place that name is written: every command a role prints for its reader to run (a
refusal's next step, a status line's `details:`) starts with it, and the dispatcher's own
suite pins it to the dispatcher's file name, so renaming the dispatcher fails that test
rather than leaving the roles printing a command that no longer runs. It lives here
because every part of the project already reaches this folder.

## The project version

`project_version()` is the one reader of the project's version: `[project].version` in
`PYPROJECT`, the `pyproject.toml` one level above this folder. It never raises: an
unreadable, undecodable, or malformed manifest, or one with no text `version`, reads as
`UNKNOWN_VERSION` (`unknown`), because a version is only shown or sent, and a broken
manifest must not stop the command that wanted it. It lives here because every part of the project already
reaches this folder.

## The command line

`contract.py` checks one record file, or one baseline: a document carrying
`baseline_type` is checked against the baseline schema, anything else as a submission.

```text
contract.py --record FILE [--json]
```

| Option | Meaning |
| --- | --- |
| `--record` | The JSON file holding one submission or one baseline (required). |
| `--json` | Print the findings as a JSON array of `path` and `message`. |

Exit codes: 0 valid, 1 invalid (each finding printed), 2 unreadable record or contract (a
defaults file, when a listen needs its limit).

```bash
python contract.py --record samples/invalid/missing-artist.json
```

prints one `path: message` line per finding, here
`payload/0/track_metadata: 'artist_name' is a required property`, and exits 1.
