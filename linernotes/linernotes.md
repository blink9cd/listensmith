# linernotes

The listensmith role that finds an artist's summary and photo, and an album's cover, for the
artists and albums you actually listen to, and keeps them in the data folder beside
the listen store. It serves the live page's artist panel and the cover of a streamed song,
which the relay reads through [the read API](#the-read-api).

Run it as `python listensmith.py linernotes <command>`, or as `linernotes.py <command>` directly,
which is how launchd runs it. The hand check is
[`samples/README.md`](samples/README.md).

## Design rules

- Artist pictures and summaries are fetched from open sources and kept locally:
  MusicBrainz for the identity, Wikipedia and Wikimedia for a summary and a photo. Only
  artist names are sent, never a listen; lyrics are never fetched. A bulk command walks the
  albums folder's tags; an unsure match goes to a review list; your override wins; each
  photo keeps its credit. MBIDs are kept in the cache, never written into an audio file.
- A streamed song's cover: the catalog ID, or the artist and album, goes to Apple's public
  lookup, and the cover is downloaded once and kept. An unsure match goes to the same
  review list.
- A first play starts a fetch through the watch agent, which reads new store rows
  read-only on a timer; the relay calls the same fetch (`fetch_now`) when a `playing_now`
  names an artist with no info. The store is unchanged.
- `cover_art` is imported in place, one copy, from its folder at the repository root; its
  relative location is named once, in `COVER_ART`.
- The cover lookup lives inside linernotes, sharing its agent, cache, review list,
  and status.
- The User-Agent is `listensmith-linernotes/<version>`, read from this project's
  `pyproject.toml` (`unknown` when it cannot be read), with no contact. A refusal (an HTTP
  status in `REFUSAL_STATUSES` from MusicBrainz or a Wikimedia host) is reported by name,
  saying a contact may be needed.
- Any lead image is kept with its credit: its license, or "non-free", with author and
  source.
- A match without a tagged ID is sure only when exactly one candidate has an album matching
  one of yours, by `cover_art`'s `pick_album` rule (qualifier veto included). Ties and
  misses go to review.
- Your answers live in a plain TOML file in the data folder, written by `override`, with
  supplied files copied beside it; the fetched cache stays a rebuildable SQLite file.

A failed request is retried on a schedule (see *Retries*). A `sure`, `review` or `no_match`
row is held until an override clears it.

## Commands

| # | Command | Job | Exit |
| --- | --- | --- | --- |
| 1 | `bulk` | Walk the albums folder's tags and fetch every artist not yet held, printing each artist's line (`state  name  detail`) as it finishes, `unreadable <file>` for a file or artist folder that cannot be read, and one line of counts at the end. Waits up to `BULK_LOCK_WAIT_S` for a watch pass's lock. | 0 done, 1 an artist failed, 2 could not run |
| 2 | `watch` | Fetch the artists and album covers of the store's listens past the cursor; then retry up to `RETRIES_PER_PASS` failures whose retry time has come, oldest first (see *Retries*). A pass every `WATCH_INTERVAL_S` until stopped, as the agent runs it; each pass's outcome is recorded for `status`, a pass whose overrides file is refused included. A pass that finds the lock held does nothing. | 0 |
| 3 | `fetch` | Fetch one artist now, through `ln_read.fetch_now`, the relay's entry point. A failed artist is retried at once; a held one is skipped. | 0 sure, review, no match, or held; 1 failed or refused |
| 4 | `review` | Each unsure artist's candidates (MBID, name, disambiguation, your albums each matched) with the exact `override` commands that answer it, and each missed cover with its reason, key, and answering command. An entry the overrides file already answers (an MBID, a no-match, or a cover image) is left out. | 0 |
| 5 | `override` | Record your answer in the overrides file; see *The overrides file*. An MBID or a no-match clears the artist's cache row, and a cover image the cover's. The artist is then fetched with the answer by `fetch --artist NAME`, the next `bulk`, or a watch pass that meets a new listen of it; a held row that disagrees with an MBID ruling is fetched again too. | 0 saved, 1 refused |
| 6 | `show` | What is held for an artist, overrides applied: state, MBID, summary, page, photo (a path inside the data folder) and credit. | 0, 1 not held |
| 7 | `status` | The watch and daily agents, the config, the overrides file (refused needs attention: it stops every run), the counts of artists and covers by state, failures past their retry time (an artist only `bulk --retry-failed` can retry counted apart), and the last watch pass; a loaded watch agent with no good pass in `STALE_AFTER_S` needs attention. Text quoted into a reason is printable ASCII, cut to `QUOTED_REASON_MAX`, and a time no calendar holds reads "out of range". The review backlog is a row, never a fault. | 0 healthy, 1 needs attention, 2 not installed or cannot judge |
| 8 | `install` | Refuse a linked git worktree, write `linernotes.toml` when `--albums` is given, and load the watch agent; with `--daily`, a daily `bulk` at `DAILY_TIME` too, and without it remove one an earlier install loaded. | 0, 2 |
| 9 | `uninstall` | Unload both agents; the cache, the overrides, and the config stay. | 0, 2 |

A refusal is one `ERROR:` line on stderr naming the option or the entry, never the value:
exit 1 for `override`, `fetch --mbid`, and `fetch --artist`, exit 2 for every other
command (a bad config or overrides file, a store of another schema). `status --session-check` prints one line per
problem, with the home folder as `$HOME`, nothing when healthy or not installed, and
always exits 0 within `SESSION_BUDGET_S`, so a start-up script can run it safely.
`status --json` prints the same report as the one JSON object the store's
`status --json` prints (*The JSON form* in [store.md](../store/store.md)), with `tool`
`linernotes`, and exits with the text form's code; with `--session-check` it is refused,
exit 2. Its launchctl calls and lock waits are clamped to the store's `JSON_BUDGET_S`,
under the Monitor's 20-second limit on a status command.

Every line a command prints goes through `stdio_utf8.spell_unsafe` (`ln_run.emit`), because
an artist, album, or file name comes from a tag or the store: a control character, an escape
sequence, or a direction override in one is printed as its escape (`\x1b`, `\u202e`), so it
cannot forge or hide a line of `review`. A command `review` prints for such a name (a
right-to-left mark in a Hebrew or Arabic name is one) carries the artist's key in
`--artist=` instead of the name, because the spelled escape would paste as other words; the
key keys to itself, so the pasted command files the ruling under the same artist.

| Option | Command | Meaning |
| --- | --- | --- |
| `--albums DIR` | `bulk`, `install` | The albums folder; `bulk` defaults to the configured one, and with neither exits 2. |
| `--retry-failed` | `bulk` | Retry failed artists now instead of at their retry time. |
| `--once` | `watch` | One pass, then exit. |
| `--artist NAME` | `fetch`, `override`, `show` | The artist; required for `fetch` and `show`. |
| `--album TITLE` | `fetch` | An album title to match on; repeatable. |
| `--mbid ID` | `fetch`, `override` | A MusicBrainz artist ID, checked before use (upper case is lowered). |
| `--no-match` | `override` | No MusicBrainz artist is this one. |
| `--summary-file FILE` | `override` | A UTF-8 summary, within `SUMMARY_MAX_BYTES`, shown instead of Wikipedia's. |
| `--photo FILE` | `override` | A jpg, png, or webp, within `IMAGE_MAX_BYTES`, shown instead of the fetched photo. |
| `--photo-credit TEXT` | `override` | The credit shown with `--photo`. |
| `--cover-key KEY` | `override` | A cover key as `review` prints it, with `--image FILE`. |
| `--image FILE` | `override` | The cover image for `--cover-key`. |
| `--session-check` | `status` | One line per problem, nothing when healthy or not installed, always exit 0. |
| `--json` | `status` | The health as one JSON object, for a program; not with `--session-check`. |
| `--daily` | `install` | Also load the daily bulk agent. |

`override` takes `--artist` with exactly one of `--mbid`, `--no-match`, `--summary-file`,
and `--photo`, or `--cover-key` with `--image`; any other mix is a usage error, exit 2.

## The overrides file

`<data_dir>/linernotes/overrides.toml` holds your answers, the one file here that
cannot be rebuilt by fetching again, so it belongs in a backup. `override` writes it, and
you may edit it by hand:

```toml
[artist."The Paper Lanterns"]
mbid = "00000000-0000-4000-8000-000000000001"
summary = "An invented band from an invented harbor town."
photo = "photo-1a2b3c4d5e6f7a8b.jpg"
photo_credit = "Photo by an invented photographer"

[cover."catalog-1700000001"]
image = "cover-catalog-1700000001.jpg"
```

An artist table holds any of `mbid` (or `no_match = true`, never both), `summary`,
`photo`, and `photo_credit`; a cover table holds exactly `image`. Unknown fields and
sections are refused, an MBID is lower-cased on load, and `photo` and `image` must be bare
file names inside `overrides/`. A save rewrites the file whole, so a comment written by
hand is lost at the next `override`. Your files are copied into `overrides/` as
`photo-<sha256(artist key)[:16]>.<ext>` or `cover-<cover key>.<ext>`, mode 0600 in a
0700 folder, after their suffix (`IMAGE_SUFFIXES`), size, and magic bytes are checked. A refusal names
`artist "<name>"` or `cover "<key>"`, never the value. A ruling never writes a file another
entry names: one whose file name another entry holds, in any letter case (an entry edited
by hand), is refused (`NAME_HELD`), and that entry's file is yours to rename. A photo
ruled before the artist keys changed keeps its `artist-<hash>` name, which no new ruling
writes, and one ruled for a name holding a variation selector, or a letter or accent the
key now composes, keeps the `photo-<hash>` name its old key gave: the entry names its
file, so it still applies, and the next photo ruling for that artist writes today's name
and removes the old file.

Two entries for one artist are refused: the whole file, naming the second entry, until you
merge them by hand. The artist key has changed four times, so a file written before a
change can hold two entries the key now merges. The table lists each change, oldest first.
The key's *spelling folds* are the two it shares with `cover_art`'s matcher: "&" reads as
the word "and", and an apostrophe ("'", "’", or the modifier "ʼ") is deleted.

| # | The change | What it newly merges or splits | How a cover entry filed before it still applies |
| --- | --- | --- | --- |
| 1 | The key keeps every script's letters and a trailing qualifier, and composes accents with NFKC. | Merges "Café Lantern" spelled with a composed accent and with a decomposed one, as a macOS folder name may spell it. | An entry from before it (a hash that left out the qualifier) applies to that album whatever its qualifier. |
| 2 | It deletes emoji and ideographic variation selectors. | Merges "I ❤️ NY" with "I ❤ NY", and "❤️" with "❤"; splits "❤️" from "⭐️", which the key before it merged. | An entry from before it applies to the album spelled with its selector, as it was filed, and, for an emoji-only name, to any name that key merged with it. |
| 3 | It applies NFKC again after casefold and once more to the finished key, so a key always keys to itself: casefold can split a letter such as "ΐ" or "ǰ" into a base and marks, and a deleted apostrophe can leave a letter beside an accent. | Merges names such as "ᾂ́" and "ἂί", which the key before it kept apart. | An entry from before it applies to the album as it was filed and to any spelling that key read alike. |
| 4 | A name the spelling folds erase, such as "ʼ" (U+02BC, a modifier apostrophe, which counts as a letter) alone, keys by its own text, as a name of punctuation alone does, where the key before it left it blank. | Merges no two names; an entry for such a name, refused before as a blank name, is now read. | An entry from before it applies to the album as it was filed and, where the spelling folds erase the artist or the album name, to any other name of that kind, which that key read alike. |

File one under the key `review` prints today to cover every spelling.

## Where things live

Everything is under the listen store's data folder, in `linernotes/`: the cache (SQLite,
rebuildable by fetching again), `overrides.toml` and `overrides/` (your answers, not
rebuildable), the fetched `covers/` and `photos/`, the run lock (`run.lock`), beside it the
last MusicBrainz request's time (`musicbrainz.last`), and `logs/`. The role's settings are
in `linernotes.toml` under `$HOME/.config/listensmith/`, which holds the albums folder
`install --albums` was given. Private files are written atomically, mode 0600, inside
folders made 0700. The store itself is only ever opened read-only.

## What leaves the Mac

Only artist names, album names, MBIDs, Wikidata IDs, page titles, file names, and
catalog IDs, and never a listen, a path, or a play count. Each goes only to the service
that needs it:

| Service | What it is sent | Used for |
| --- | --- | --- |
| MusicBrainz | An artist name, or an MBID to read; release groups for a chosen artist | The identity and the Wikidata link |
| Wikidata and Wikipedia | A Wikidata ID, an English page title, a file name | The summary, the lead image, and its license and author; three lookups, with `pilicense=any` so a non-free image is found and marked |
| Apple's lookup | A catalog ID, or an artist and album | A streamed song's cover |
| Apple's artwork host (`COVER_HOST` and its subdomains) | Only the artwork URL Apple's search answered | The cover image itself, downloaded once. The host is checked on the first request only: a URL on any other host is a review and is not requested, while a redirect from Apple's host is followed as `bounded_fetch` documents (to https only, never to a refused URL) |

Every request goes through `bounded_fetch` (https only, bounded body, `TIMEOUT_S` per call),
MusicBrainz is paced at `MUSICBRAINZ_INTERVAL_S` on one clock shared by every process that
fetches: each request reads and rewrites `musicbrainz.last` under the run lock (a missing
file means no wait; an unreadable one, or one dated in the future, one whole interval), and
every ID is checked before it enters a URL. A credit or page URL is kept, and a cover URL
downloaded, only when `ln_http.https_host` finds a host in it and that host is on the
allowed domain (Wikimedia, or Apple's artwork host). `https_host` requires
`bounded_fetch.https_url_or_none` (https, no userinfo), no backslash in the authority, and a
host that is a plain DNS name (`DNS_HOST`), with a port that is one number if it has one: on
each of those, Python and a browser can read different hosts. Summaries, authors, and license
names are cut to `SUMMARY_MAX`, `AUTHOR_MAX`, and `LICENSE_MAX`, and an English page title
longer than `TITLE_MAX` is no page.

## How an artist is fetched

1. The overrides file is read first: your answer wins over everything fetched.
2. A tagged MBID, when the artist has exactly one across all its tracks, is used as is.
   Otherwise MusicBrainz is searched and each candidate's release groups (up to
   `GROUP_PAGES_MAX` pages of `GROUP_PAGE`) are matched against your albums by `cover_art`'s `pick_album` rule (*Design rules*).
3. A sure identity fetches the Wikidata link, the English page's summary, and the lead
   image's credit, and keeps the photo (`PHOTO_WIDTH` wide) in the data folder. A `FetchFailed` is
   recorded with its retry time. A credit or photo request that fails once the page is found
   costs only the photo: the artist is held as sure with its summary and no photo, and
   neither `watch` nor `bulk --retry-failed` asks for that photo again (a held row is not
   due). An `override --photo` supplies one.

The tags walk reads only tags and writes nothing into an audio file. The album artist
wins unless blank or "Various Artists", and then its ID comes from the album-artist ID tag
(`ALBUM_ARTIST_MBID_TAG_KEYS`) alone, never the track artist's; albums fall back to the
album folder name; a file that cannot be read is reported by name as `unreadable`. mutagen (GPL-2.0-or-later, pinned in
`pyproject.toml`) is the reader.

A cover (`fetch_cover` in `ln_cover.py`) is asked for by a catalog listen's ID, or by the
artist and album of any other listen (`release_name`), keyed `album-<hash>`. It checks the
request before any network call: your cover image wins, answered at once with no cache
row, a cover already settled or not yet due is skipped, a non-numeric catalog ID or a
request with neither catalog ID nor artist and album is a review (the value is never
echoed), and otherwise Apple's lookup (`LOOKUP`) names the artist and album, `cover_art`
finds the artwork URL, and the image (`COVER_WIDTH`) is downloaded once, from `COVER_HOST`
only (a URL elsewhere is a review, `FOREIGN_COVER_HOST`), and written 0600.
Apple having no cover is a review, since asking again would not change the answer; a failed
request, an album search Apple did not answer (`SEARCH_FAILED`) included, is a failure and
retries.

## Retries

A failed artist or cover is retried after `RETRY_FIRST_S`, doubling to `RETRY_CAP_S`. Two
runners retry, with different reach:

- `watch` retries up to `RETRIES_PER_PASS` due failures per pass, oldest first, from the
  cache: a cover is rebuilt from its cache row, and an artist is rebuilt with the albums heard
  for it in the store. So it retries a failed cover and an artist the store has listens of.
- `bulk` retries the artists known only from the albums folder (no listens), because only the
  folder's walk has their albums and tags. Run daily with `install --daily`, or by hand with
  `bulk --retry-failed` to ignore the retry time.

`status` counts failures past their retry time, and names `bulk --retry-failed` for the
artists only it can retry.

One artist or cover whose fetch raises anything but a failed request (a bug) is recorded as
failed, its reason the exception's type name, on the same retry clock, and the run goes on:
one bad row neither stops a bulk run nor holds the watch cursor. The watch log names a
failed pass by its exception's type, and adds the message only for the refusals whose
messages hold no path or value (an overrides, cache, or store-schema refusal); a config refusal can name
the config file's path, so it is logged by its type and `status` shows its message.

## The read API

The relay imports `src/ln_read.py`. `artist_info(paths, name)` returns what is held for
an artist with the overrides applied, or None; `cover_for(paths, catalog_id=..., artist=...,
album=...)` returns the held cover file, or None. Both read the cache read-only and never
create it; both raise `OverrideError` when the overrides file is refused, and
`sqlite3.Error` when the cache cannot be read.
`recent_albums(paths, limit=...)` returns the `limit` most recently heard distinct (artist,
album) pairs from the store, newest first, for the live page's cover wall: each a
`RecentAlbum` carrying the newest listen's time, track name, and, from its stored body,
`ls_file_path` and `ls_catalog_id`. It reads the store read-only, never writing it, applies
the store's corrections at read time (an ignored play is not counted, an amended one reads
as amended), skips a listen with no album, and returns `()` with no store or a `limit`
below 1; an album's `last_listened_at` is its newest listened piece's time (a piece, not a
play's start). A damaged body costs that album its path and catalog ID, never the call.
`fetch_now(home, seed)` fetches one artist now under the run lock, answers "skipped" at
once when a run holds it, and returns a "failed" outcome rather than raising for a network
failure. Left to itself it builds the paced real fetcher (`ln_host.real_fetch(home)`), whose
pacing lives in `musicbrainz.last` under the run lock, so MusicBrainz's one request a second
holds across calls and across processes; a caller may still build one and pass it as `fetch=`.

## Layout

| Module | Responsibility |
| --- | --- |
| `src/ln_libs.py` | Imports `store_libs` once, because `store_config` needs the contract folder it puts on the path, and finds each shared library with its one lookup. Puts the shared libraries, the store's `src/`, and `cover_art` on `sys.path`; `cover_art`'s location is named once, in `COVER_ART`. |
| `src/ln_types.py` | The frozen dataclasses passed between modules. |
| `src/ln_http.py` | The fetch seam: pacing (MusicBrainz at one request per second, on one clock kept in a file across processes), failure wrapping into `FetchFailed` (its host and path printable and capped by `printable`), the User-Agent read from the project's `pyproject.toml` (`listensmith-linernotes/unknown` when it cannot be read), the image signature check, and `remote_text`, which strips control and format characters from text a service sent. |
| `src/ln_names.py` | The artist key (every script's letters, digits, and marks, casefolded after NFKC and composed by NFKC again, the qualifier kept, "&" read as "and", an apostrophe dropped, and variation selectors deleted, as `cover_art`'s matcher does; a name of punctuation alone, or one the spelling folds erase, keys by its text), the frozen album keys of schemas 1, 2, 3, and 4, and the cover keys, each name cut to `NAME_MAX_CHARS` first. |
| `src/ln_cache.py` | The SQLite cache: artist and cover rows (an older schema's rows moved to today's keys on open, from any older schema in one pass, except one naming a file, which is dropped to be fetched again, its file left on disk), the retry clock (a day, doubling to a week), the due failures a watch pass retries, the cursor, and the `meta` keys recording the last watch pass. |
| `src/ln_paths.py` | The data folder (the store's), the role's subfolders, and the `albums` setting in `linernotes.toml`. |
| `src/ln_tags.py` | Artist seeds from the tags of an albums folder, read with mutagen (album artist first, a tagged MusicBrainz artist ID kept); only tags are read, nothing is written into an audio file. |
| `src/ln_musicbrainz.py` | The MusicBrainz client: artist search, release groups, and the Wikidata relation, with parsers that never raise and an ID check that keeps a bad ID out of a URL. |
| `src/ln_match.py` | The identity match: a candidate whose name or alias is the seed's, judged against your albums through `cover_art`'s `pick_album`; exactly one album-backed candidate is sure, anything else is review. |
| `src/ln_wiki.py` | The Wikidata and Wikipedia client: the English title, the page summary and lead image, and the image's license and author (a non-free image is kept and marked). |
| `src/ln_overrides.py` | The overrides file: load, validate, and save, with your files copied into `overrides/` after their suffix, size and magic bytes are checked. |
| `src/ln_cover.py` | A catalog ID (or artist and album) to a cover kept in `covers/`, a review when Apple has none. |
| `src/ln_artist.py` | One artist end to end: override, tagged ID, then `ln_match`'s match; a sure identity fetches the Wikidata link, summary, and credited photo into the cache, and a `FetchFailed` is recorded with its retry time. |
| `src/ln_store_read.py` | `open_readonly`, the store's one read-only SQLite opener (defined in `store_db`), through which the cache's and the store's reads both open (a `mode=ro` URI that never creates the file, waiting up to the caller's timeout for a lock, which `status` clamps to its budget); and new `listens` rows past the cursor: one seed per artist key and one cover request per cover key (a catalog listen's `ls_catalog_id` read from the stored body, else the listen's artist and album), and the albums heard for an artist key, for a retry; a damaged catalog body costs that row's cover, never the pass. And `recent_albums`, the newest distinct albums with corrections applied through `store_correct`, reading the newest listens first and one body per album. |
| `src/ln_run.py` | The bulk run over the albums folder and the watch pass and loop over the store, under one run lock; a line per artist as it finishes, the counts, due retries in each watch pass, and exit codes 0, 1 (a failure) and 2 (could not run). The loop notes each pass's outcome in the cache's `meta` table for `status`. |
| `src/ln_host.py` | The process-level facts every command reads, in one injectable `Host` (the store's shape, plus the paced real `fetch`). |
| `src/ln_read.py` | The relay's read API: `artist_info` and `cover_for`, read-only with overrides applied, `recent_albums` for the cover wall, and `fetch_now`, which skips at once when the run lock is held. |
| `src/ln_agents.py` | The watch agent (kept alive) and the optional daily `bulk` agent at `DAILY_TIME`, logging into `<data_dir>/linernotes/logs`, refused from a linked worktree. |
| `src/ln_status.py` | `status`'s checks and the session-start lines, clamped to `SESSION_BUDGET_S`; the report's frame is the store's `store_report`. |
| `src/ln_cli.py` | Every command's handler but `override`; `review` leaves out what the overrides file answers. |
| `src/ln_cli_override.py` | `override`: your files copied in (a re-ruled photo's earlier file removed), the overrides file saved, the answered cache row cleared. |

## Known limits

- A correction made in the store (a misspelled artist name amended later) is not applied to
  rows a watch pass already read; at worst it costs one review entry.
- A bug-class exception in one watched row (anything but a failed request) is recorded as
  that row's failure by type name and retried on the clock; it repeats on each retry until
  the bug is fixed, and `status` counts it with the failures past their retry time.
- A failed artist the store has no listens of is retried by `bulk` alone (see *Retries*);
  until then `status` counts it as past its retry time.
- English only: the summary and the photo come from the English Wikipedia page, so an
  artist with no English page has an identity, but no summary and no photo.
- `override` races a watch pass already fetching that artist: the pass can rewrite the row
  after `override` cleared it. Run `override` again; a row that disagrees with an MBID
  ruling is also fetched again the next time that artist is.
- A store rebuild renumbers `listens`, and the cursor is not reset, so new listens below the
  old cursor are never read. After a rebuild, delete the cache's cursor row (or the cache,
  which is rebuilt by fetching again).
- A watch pass over a large backlog of new listens (a first run over a full store) can run
  longer than `STALE_AFTER_S`, and `status` flags the agent until it finishes.
- A contact is not sent to MusicBrainz; a refusal shows in the run's output and in
  `status`, and a contact setting is added if one proves necessary.

## Tests and the live check

From the repository root, `python linernotes/test_linernotes.py` runs the grouped suites
in `tests/`, and `samples/test_replay.py` and `samples/test_make_albums.py` test the
hand check's two scripts. Every connection to a host other than loopback fails the test
(`tests/_ln_fixtures.py`), and no test touches the real home, launchd, or the network.

`tests/test_ln_live.py` is an opt-in smoke test against the real services, the only place
a real name is used, and it reads the name from the environment so none is ever
committed. Run it by hand:

| Variable | Meaning |
| --- | --- |
| `LISTENSMITH_LIVE` | Set to `1` to run it; otherwise it is skipped. |
| `LISTENSMITH_LIVE_ARTIST` | An artist name to fetch. |
| `LISTENSMITH_LIVE_ALBUM` | One of that artist's album titles, to match against. |
| `LISTENSMITH_LIVE_CATALOG_ID` | Optional: a catalog ID, to fetch one streamed cover. |

It lifts the tripwire for itself alone, fetches into a temporary home, and prints the
User-Agent it sent.

## Personal data

Real listens, library contents, and artist names never enter this folder or any fixture:
fixtures, samples, and tests use invented artists, MBIDs, IDs, and URLs. The
cache and the overrides live only in the data folder, outside the repository, and the
overrides file is the one part of it worth backing up.
