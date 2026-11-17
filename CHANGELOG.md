# Changelog

Notable changes to this project, newest first.

## 0.2.0 - 2026-11-17

### Added

- The live page shows a caption under the art: the title (with a heart when the track is
  favorited in Music), the artist, and the album and year. The relay's `now` event carries
  `track.year` and `track.favorited` when the record has them, and reads a year sent as a
  whole float, such as `2021.0`, as an integer.
- Timed lyrics hold the current line a third of the way down the pane, under an
  elapsed / total header with a progress bar, and close with an end mark. The lyrics can
  be dragged or scrolled by mouse, touch, or wheel, and glide back to the current line 4
  seconds after the last input.

### Changed

- By default the live page holds the screen Wake Lock only while a track is playing or
  paused; add `?awake=always` to the page's address to keep a dedicated display awake at
  all times.
- linernotes' artist and album keys delete emoji and ideographic variation selectors, so
  "I ❤️ NY" and "I ❤ NY" are one artist, and apply NFKC again after casefolding and once
  more to the finished key, so a key always keys to itself and a key `review` prints
  names the same artist when pasted back as `--artist=`. The cache moves to schema 4 on
  open, re-keying its rows from their stored names in one pass; a moved row that names a
  photo or cover file is dropped to be fetched again, its file left on disk. An overrides
  file holding entries for two names the key now merges is refused until you merge them.
  See `linernotes.md`.
- linernotes paces its MusicBrainz requests through one record, `musicbrainz.last`
  beside the run lock, so the relay and the watch agent share one interval rather than
  each keeping its own. A missing record means no wait; an unreadable, malformed, or
  future-dated one waits one interval. The record is read without following a link or
  blocking on a pipe.
- Each store subcommand's `--help` states its own exit codes. A status time no calendar
  holds reads `out of range` in every report, and the relay's exit 2 reads
  `CANNOT JUDGE`, as the store's and linernotes' do.
- The bundled `cover_art` matcher keeps the letters of every script, deletes variation
  selectors, compares a title with no letter, digit, or mark by its own text, and matches
  a blank album name to nothing, so a non-Latin or symbol-only title no longer matches
  the wrong album.
- The bundled `run_lock` takes `private=True`, which refuses a symlinked, foreign, or
  multiply linked lock file and creates the file `0600` in `0700` folders, and `atomic_write` gains `create_bytes`
  and `read_bytes_nofollow` and creates a staging file `0600` when its final mode is set
  after; see each library's companion doc.
- Tests and comments only otherwise: the property tests load one deterministic Hypothesis
  profile, invisible characters in tests are written as escapes, `relay.md` is split, its
  "What the relay reads" section now in `relay-reads.md`, and comments and docstrings
  gain serial commas.

### Fixed

- The live page no longer redoes style and layout on every animation frame, no longer
  flashes black between tracks (a brief idle holds the last track for 5 seconds), and no
  longer reloads the art when the lyrics arrive.
- The store refuses a request carrying two `Host` headers with 403, as the relay does:
  it accepts exactly one, its own loopback origin.
- The relay reads a cover atom that declares a size far past the end of its file as over
  the cap on every file system. On Linux, ext4 refused the seek, and the cover read as an
  error instead.
- `install` makes a missing export folder, mode `0700`, before writing its config. Before,
  it exited 0 and the export agent's first run failed on the missing folder. Only the
  folder itself is made: a missing parent, such as an unmounted drive's path, is refused
  and named, and so is a name held by something that is not a folder, a dangling link
  included, each with exit 2 and nothing written. The folder is made with an exclusive
  `mkdir` and its mode set through a descriptor that refuses a link, so a link planted at
  that name while `install` runs is refused rather than having its target's mode changed.
- The relay's replay sample refuses a bad `--port` with the relay's own message, exit 2,
  before the relay starts.
- The bundled `bounded_fetch` and `cover_art` refuse a URL with a backslash anywhere in
  its host part, which Python's `urlsplit` and a browser read as different hosts.
