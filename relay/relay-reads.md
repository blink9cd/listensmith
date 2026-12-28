# relay: what the relay reads

Part of the relay role's companion, [relay.md](relay.md), which covers the commands, the
config, the endpoints, how a view is made, and the known limits.

## What the relay reads

### From the Mac's own files

| What | Where | Why |
| --- | --- | --- |
| The config | `~/.config/listensmith/relay.toml` | The roots, the `.local` name, the port, and the idle window. |
| The token | `~/.config/listensmith/token`, which the store makes | The write path's check. |
| The store's config | `~/.config/listensmith/store.toml`, when present | Only its port, so the relay never binds the same one. |
| The contract's defaults | `contract/defaults.json` | The relay port and `stale_after_seconds`. |
| The playing file | `ls_file_path`, under a root | Its tags, its embedded pictures, its `.lrc` and `.txt` sidecars, and its folder's cover. |

A record's `ls_file_path` is client text, so it is refused unless it is absolute, has no
NUL byte, and resolves to a regular file below a root. A `..` that climbs out, a
symlink pointing out, a directory, a FIFO, a missing file, and the root itself all refuse,
and a folder that merely shares a root's prefix is outside it. The comparison runs on the
real paths, so a root configured through a symlink confines exactly as its target does.

Every file read opens through `rl_files.open_regular`: it opens a file once, read-only,
without blocking, and without following a final symlink unless asked, and checks it is a
regular file through that descriptor, raising `NotRegularFileError` (not an `OSError`)
when it is not, so the tags reader can name that failure apart. Every whole-file read
then goes through `rl_files.read_regular_capped`, which reads at most its cap plus one
byte and answers None past the cap, on any `OSError`, or for a file that is not regular,
closing the descriptor every time;
the `.lrc` and `.txt` sidecars go through `rl_files.read_text_capped`, which adds the UTF-8
decode with a BOM dropped and answers None for a body that is not UTF-8.

### Tags

Only a SYLT frame in milliseconds is read, because lyricsmith (a separate lyrics tool, not
part of this repository, that embeds lyrics in MP3s and writes `.lrc` sidecars beside
them) writes milliseconds; one in MPEG frames is skipped. Its lines come back in time order, each without the line breaks a
writer stores around it, and with no word timing. Lyrics past 1 MiB in UTF-8, SYLT and
unsynced alike, are treated as absent, and blank unsynced lyrics are none. A SYLT frame is
also held to the `.lrc` reader's caps: its entries are read in file order and stop before
the one that would pass `rl_lrc.MAX_LINES` lines or `rl_lrc.MAX_LYRICS_CHARS` characters
of text, so a frame of many empty entries cannot build a line for each. A file mutagen
cannot read gives empty tags rather than an error; an MP3 whose ID3 tag has no audio
frames after it still reads. A frame whose fields are not the types mutagen promises gives
empty tags too, named by its exception's type.

Pictures come back front cover first (picture type 3), then the rest in file order. Each
one's type is taken from its bytes, never from the tag's MIME text, and a picture that is
neither JPEG nor PNG, or past 32 MiB, is dropped before the order is chosen. FLAC picture
blocks are read, and so are Vorbis `METADATA_BLOCK_PICTURE` comments, whose base64 length is
checked against the cap before it is decoded. mutagen reads each part of a tag whole by the
size the file declares, and an MP4 atom may declare 64 bits of length, so mutagen reads
through `rl_capped.CappedReader`. It refuses any read that would take the file's total past
`MAX_TAG_TOTAL_BYTES`, 64 MiB, so many parts cannot add up, and any one read over
`MAX_TAG_READ_BYTES`, which is no larger. A real tag fits: two 20 MiB pictures, or one at
the picture cap, with the small reads around it. It asks the file for no more than the file
holds past where it is, because a file object allocates the size it is asked for before it
reads: so a declared size alone never allocates, and a read peaks at about its own size,
with no second copy. A seek farther past the file's end than the whole budget could read
is refused the same way: mutagen skips an atom by seeking past its declared length, and a
filesystem may refuse a target that far itself (ext4 fails it with `EINVAL`), which mutagen
would report as a malformed file rather than one over the cap. A refused read or seek gives
the whole file empty tags with `over_cap`, even
where mutagen catches the error. So whatever size a hostile file declares, reading its tags
reads at most the per-file budget, and the 32 MiB picture cap then applies to each picture
kept.

That budget bounds bytes read, not memory. What mutagen builds from them costs about 14
to 35 times the bytes read for a file of many tiny frames or entries, which is why the
budget is held to 64 MiB rather than the most an ID3 tag can declare. The bound applies to
each read, and reads run concurrently, so several reads may each cost that much at once.
Two kinds of request read tags: a loopback write that resolves a new track (it needs the
token, and loopback holds at most `LOOPBACK_MAX` connections), and a `/cover/<key>` read from any home-network
peer, which reads its album's newest file on each request. Cover reads are bounded apart:
one at a time per peer, at most `rl_recent.COVER_READS_MAX` at once from the home network
and one more from this Mac's loopback, and one that finds no turn within
`rl_recent.COVER_WAIT_S` is answered 503 without reading (*How many at once* in
[relay.md](relay.md)).

mutagen inflates a compressed ID3 frame whole with `zlib.decompress`, which has no output
bound, so a tag of a few kilobytes could hold a frame of any size, in every format mutagen
reads ID3 frames from: MP3, TrueAudio, AIFF, WAVE, DSF, and DSDIFF. Importing `rl_tags`
replaces the `zlib` name mutagen's ID3 frame module uses with `rl_tags.BOUNDED_ZLIB`, whose
`decompress` first counts a frame's output a chunk at a time, dropping it, and refuses one
that would pass `MAX_TAG_INFLATE_BYTES` (the picture cap plus a picture frame's slack: no
larger frame could be kept) or what the current read's budget has left; only a frame within
both is inflated. What the count inflated is charged to that budget first, so a frame that
then fails still spends its share: mutagen skips a frame whose stream is cut short or fails
its checksum, and a tag of many could otherwise inflate without end. A failed count is
charged one chunk past what it saw, since zlib drops the output of the step that failed. So
the frames of one file inflate at most the budget's worth when counted, and about twice that
in all, since a frame within the bounds is inflated once more to keep it. A bomb is refused
holding none of its output, and a frame past either cap, or a failure whose charge passes
the budget, gives the file `over_cap`. The bomb tests read crafted files end to end, so a
mutagen upgrade that moved the inflate past the shim would make them fail.

The file is opened once, without following a final symlink and without blocking, checked
as a regular file through that descriptor, and handed to mutagen. So a path swapped
for a symlink or a FIFO after the roots check gives empty tags rather than reading
elsewhere or hanging. Each failure is named in `FileTags.problems` by class only:
an exception's type or errno name, or `over_cap`, `not_image`, `not_regular_file`,
`unknown_format`, or `bad_picture_block`, never a path or tag text.

### The `.lrc` reader

`rl_lrc` reads a track's `.lrc` file. `read_lrc` gives None when the file is absent,
a symlink, not a regular file (a FIFO never blocks), unreadable, over 1 MiB
(`MAX_LRC_BYTES`), or not UTF-8; a UTF-8 BOM is dropped. `parse_lrc` takes the same line
stamps lyricsmith does, `[m:ss]` with an optional 1 to 3 digit fraction after `.` or `:`,
minutes up to 9 digits, and seconds 0 to 59, expands a line with several stamps in place,
skips tags, and sorts by time with ties in file order. A text with no timed line is
untimed, verbatim.

The first well-formed `[offset:N]` line, the name in any ASCII letter case (`[Offset:]`,
`[OFFSET:]`), `N` an optional `+` or `-` and 1 to 6 ASCII digits of milliseconds,
whitespace around `N` allowed and nothing else on the line, is
kept as the timed lyrics' `tag_ms`, clamped to 60 seconds either way, and is never a
lyric line; a malformed one counts as no tag. The stamps stay as written:
the tag, with the track's saved nudge, shifts them only when `/lyrics/<key>` is served,
by the LRC sign, so a positive offset shows lyrics sooner (*The lyrics nudge* in
[relay.md](relay.md)). lyricsmith's reader is unchanged and still ignores the tag.

Unlike lyricsmith, the enhanced-LRC word stamps are kept. Each `<m:ss.ff>` starts a
word running to the next one, whitespace collapsed; text before the first is a word at the
line's own time, and a word with no text is dropped. A line's word stamps are absolute for
its first written line stamp, so a chorus written once with several line stamps gives each
later copy the same words shifted by how far its stamp is from the first one. As a
last resort for out-of-order stamps in the file, a word stamped earlier than the word
before it, or than its line, takes the time of the word before it (or of its line)
instead, so a line's words are never out of order. A malformed word stamp is text.

Word stamps ahead of a line's first line stamp are skipped, as lyricsmith skips them, so
`<00:01>[00:01]x` is a timed line at 1000 ms. After the first line stamp only line
stamps lead, so a line stamp after a word stamp is word text: `[00:01]<00:01>[00:02]x` is
one line, deliberately unlike lyricsmith, which reads two.

Every copy of a repeated line carries all its words, so a hostile file could otherwise
build words by the square of one line's length. Five caps in `rl_lrc` bound it, each set
well above any real lyric: a text line keeps its first `MAX_LINE_STAMPS` leading stamps
and drops the rest; a line with more than `MAX_LINE_WORD_STAMPS` word stamps is plain
text, with no words; and the file stops before the text line that would take it past
`MAX_LINES` lines, `MAX_WORDS` words, or `MAX_LYRICS_CHARS` characters of text. The last
bounds the answer rather than the objects: each copy of a line serializes its whole text
and every word's text, so a file within the other caps could still answer hundreds of
times its own size. The budget is a small multiple of the file cap in characters, counted
across every copy's text and words. The wire answer can be larger than the budget: the
JSON is written with `ensure_ascii`, which spells an astral character as two `\uXXXX`
escapes, 12 bytes, so up to 12 times the character budget.

### The lyrics order

| Order | Source | Rule |
| --- | --- | --- |
| 1 | `<stem>.lrc` with a timed line | Beats SYLT even where both exist, since only the `.lrc` carries word stamps. |
| 2 | The file's SYLT | Line times only. |
| 3 | A stampless `<stem>.lrc` | Its whole text, untimed. |
| 4 | `<stem>.txt` | Its whole text, untimed. |
| 5 | The unsynced tag | ID3 USLT, MP4 `©lyr`, or Vorbis `LYRICS`. |
| 6 | None | The artist panel's turn. |

Whichever source wins, the track table then drops its credit lines (`rl_credits`, the
config's `hide_lyric_lines`): a line a pattern finds goes, timed or untimed, and nothing
takes a dropped timed line's place, so credits at the top give way to the page's intro
mark. Untimed text also loses the blank lines its credits led. Lyrics left with no line
count as none. The files are never changed.

The `.txt` is read by `rl_lyrics.read_sidecar`, at 1 MiB and decoded as the `.lrc` is. A
sidecar that is a symlink, a FIFO, over the cap, or not UTF-8 is absent; one that exists
(`os.path.lexists`, a dangling symlink included) but reads as None is named by class,
`lrc_unreadable` or `txt_unreadable`. A blank sidecar is no lyrics, and no problem.

### Art

| Order | Source | Rule |
| --- | --- | --- |
| 1 | The file's tags | The first picture `read_tags` gives. |
| 2 | The file's folder | `cover`, `folder`, then `front`, each as `.jpg`, `.jpeg`, then `.png`, matched without regard to case. A cover that is a symlink, not a regular file, over the cap, or not an image is skipped for the next. |
| 3 | linernotes | `ln_read.cover_for` by catalog ID, then artist and album, when no file was read: a stream, or a path the roots check refused or that is missing. A file that was read never falls through to it, even with no art of its own. |

An image is read at most one byte past 32 MiB, so an over-cap file is refused without
being read whole. A folder cover is opened without following a symlink, which could point
out of the roots; a linernotes cover is followed, since linernotes wrote it or you
named it. Any read error on one image falls to the next candidate. `art_for` lets two
failures out on purpose, linernotes' `OverrideError` and a sqlite error from its
cache, so a broken overrides file surfaces and the caller logs it by class; every other
failure answers None.

### From linernotes

The relay reads linernotes' cache and overrides, never its network, except through
`fetch_now` below.

| Call | What it gives |
| --- | --- |
| `ln_paths.read_albums_dir` | The albums folder, `install`'s music root when none is given. |
| `ln_paths.store_data_dir` | The store's data folder, where the agent's logs go. |
| `ln_read.cover_for` | A stream's held cover. |
| `ln_read.artist_info` | A track's artist, lyrics or not: summary, page link, photo, and credit. |
| `ln_read.recent_albums` | The cover wall's newest albums from the listen store, opened read-only through `store_db.open_readonly`, corrections applied (`rl_recent`). |
| `ln_read.fetch_now` | A fetch for an artist linernotes holds nothing for, on the fetch worker ([linernotes.md](../linernotes/linernotes.md), "The read API"). |
| `ln_paths.paths_for` | linernotes' file locations under the home folder, which the track table reads through. |
| `ln_host.real_fetch` | The one fetcher `serve` hands the fetch worker, unless `--no-fetch`. |
| `ln_overrides.OverrideError` | A broken overrides file, which `art_for` and the track table let out and log by class. |

### From the store

The relay shares the store's token and its config rules. Its data is read only through
linernotes' `ln_read.recent_albums` above, read-only, for the cover wall, and never written.

| Call | What it gives |
| --- | --- |
| `store_token.token_path`, `store_token.read_token`, `store_token.TokenError` | The store's write token, which its clients and the relay share, and its refusal. |
| `store_config.config_dir`, `store_config.read_config_file` | The config folder, and the store's configured port, which the relay's must differ from. |
| `store_config.check_paths`, `store_config.outside_every_repository`, `store_config.require_utf8` | The path rules: UTF-8, absolute, outside every git work tree. |
| `store_config.make_private_folder`, `store_config.toml_string`, `store_config.FILE_MODE` | An owner-only folder, a TOML string, and the config's file mode. |
| `store_config.ConfigError` | A refusal from any of these, printed as one `ERROR:` line. |
| `store_db.StoreError` | A store of another schema, which the cover wall answers as no albums, logged by class. |

`Resolved.artist` stays linernotes' `ArtistInfo`. The server serializes it for the page as
follows; this is *The artist the page receives*.

| Page key | `ArtistInfo` field |
| --- | --- |
| `name` | `name` |
| `summary` | `summary`, or null |
| `page_url` | `page_url`, or null |
| `photo` | whether `photo` is a path, so the photo route answers |
| `credit` | `credit`'s `author`, `license`, and `source_url`, or null when `credit` is None |

`FetchWorker` runs one daemon thread over a bounded queue, calling `ln_read.fetch_now` with
one fetcher, whose MusicBrainz pacing holds across calls and, through its shared record,
across processes ([linernotes.md](../linernotes/linernotes.md), "The read API").
`submit` answers False for an artist already queued or in flight, and for a full queue,
so the caller retries on that artist's next new play. `fetch_now` is called without
`retry_failed`, so linernotes' own `retry_at` backoff still applies: an artist that
failed recently answers `skipped` until its retry time.

`on_done(name)` runs on the worker's thread after every outcome except `failed`.
That includes `skipped`, since a concurrent linernotes run may have just fetched the
artist, and `refresh_artist` answers no keys when nothing changed. A `failed` outcome is
named as `fetch_failed`, and an exception from the fetch or from `on_done` by its type,
and the thread goes on; `on_problem` is guarded too, so a callback that raises cannot end
the thread. `stop` waits at most its timeout: an idle thread ends within one queue poll,
and a fetch in flight finishes on the daemon thread. After `stop` it never runs
`on_done`, but may still name a problem to `on_problem`.
