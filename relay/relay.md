# relay

The relay role, `python listensmith.py relay`, shows what the Mac is playing on every
live page in the house. It takes `playing_now` records from the Mac's scrobbler,
decides what every page shows, reads that track's lyrics and art from the playing file,
and pushes the result to every page over server-sent events. It also serves the page
itself, `live/` ([live.md](../live/live.md)). It never reads the listen store.

The hand check is [`samples/README.md`](samples/README.md): an invented library and a
loopback relay on a temporary `HOME`, with nothing installed.

## Rulings in force

The table names the project's design decisions in force here, each by its ID.

| Ruling | What it settles here |
| --- | --- |
| C2 | A record's live position is `ls_position_seconds` plus elapsed time times `ls_rate`, which is 1.0 when absent. |
| C4 | A playing feed silent past the contract's `stale_after_seconds` is stale: the page dims and its lyrics stop. M14 says when it goes idle. |
| C7 | A record without `ls_media_type` reads as music. |
| H6 | The relay pushes to the pages over server-sent events; nothing polls. |
| H7 | The relay keeps the newest record of each player, keyed on `submission_client` and `media_player`, and the pages follow the player whose event is newest. |
| H8 | A track's `.lrc` beats its SYLT frame. |
| H9 | Word stamps are read from the `.lrc`; a line without them highlights whole. |
| H10 | Timed lyrics, else untimed lyrics beside the art, else large art, with M15's artist panel between the last two. |
| L2 | `cover_art` reaches the relay only through linernotes, whose `ln_libs` is imported last. |
| M9 | The scrobbler's sink posts each record to the relay, newest wins, never queued, and a `stopped` record ends a play at once. |
| M10 | The write token is the store's, `~/.config/listensmith/token`. |
| M11 | One process serves everything on one port, bound to every interface: the write path answers only loopback, the reads the home network. |
| M12 | The reads take no token, only a home-network peer and a `Host` that is an IP literal or the configured `.local` name. |
| M13 | Every file the relay opens for a record resolves, symlinks followed, to a regular file inside a configured root, and a page URL carries an opaque key, never a path. |
| M14 | Only a playing feed goes stale; a paused one holds. Either goes idle `idle_after_seconds` after its newest record, and `stopped` goes idle at once. |
| M15 | A track with no lyrics shows its art beside the artist panel, else large art alone; an unknown artist's new play starts linernotes' `fetch_now`. |
| M16 | The `.lrc` reader is the relay's own, matched to lyricsmith's grammar by test; nothing is imported from lyricsmith. |
| P4 | A track's art is its embedded front cover, else its first picture, else the folder's cover file, all under the roots check. |
| P7 | A stream's art is the cover linernotes holds, by catalog ID and then by artist and album. |

## The commands

`python listensmith.py relay <command>`, or `relay.py <command>` as launchd runs it. Each
command's `--help` lists its options with their defaults and states its exit
codes; the tables here say what each does. A refusal is one `ERROR:` line, with the home folder
written as `$HOME`, and exit 2.

| # | Command | Job |
| --- | --- | --- |
| 1 | `serve [--bind ADDRESS] [--no-fetch]` | Run the relay in the foreground, as the agent does, until SIGTERM or SIGINT. |
| 2 | `install [--music-root DIR ...] [--local-name NAME]` | Write `relay.toml` and load the agent. |
| 3 | `uninstall` | Unload the agent; the config stays. |
| 4 | `status [--session-check]` | The relay's health and the page's two addresses. `--session-check` always exits 0. |

| Option | Command | Meaning |
| --- | --- | --- |
| `--bind ADDRESS` | `serve` | Listen on this one IP address instead of every interface. |
| `--no-fetch` | `serve` | Start no artist fetch, so nothing leaves the Mac. |
| `--music-root DIR` | `install` | A folder the relay reads lyrics and art from, repeatable. |
| `--local-name NAME` | `install` | The Mac's `.local` name, the one a tablet reaches the page by. |
| `--session-check` | `status` | One line per problem, nothing when healthy or not installed; always exit 0. |

### serve

`serve` reads the config (with none it says "not installed" and exits 2), the token
(M10), and the page's files, once (one that cannot be read is its own `ERROR:` line and
exit 2, before anything binds), then the contract's `stale_after_seconds`, builds the
feed, the track table, the hub, and the relay, and serves. Every log line goes to
stderr, as the store's do. `--no-fetch` starts no fetch worker, so an artist's info is
never fetched and nothing leaves the Mac; the sample runs this way.

With no `--bind`, the relay listens on every interface, dual-stack: one IPv6 socket
bound to `::` with `IPV6_V6ONLY` off, so an IPv4 peer arrives as `::ffff:a.b.c.d`, which
the read checks judge as the IPv4 address it wraps. On a host without IPv6 (Python built
without it, or the IPv6 bind refused as unsupported or unavailable) it falls back to
IPv4's every interface and logs `bind ipv4 only: no IPv6` when Python has none, or
`bind ipv4 only: <class>` when the IPv6 bind is refused. `--bind` names one IP
address instead; the sample uses `127.0.0.1`. The bind looks no host name up:
`HTTPServer` would call `socket.getfqdn` on the bound address, a lookup with no timeout,
for a name nothing reads.

### The firewall prompt

When the macOS firewall is on, macOS is expected to ask, the first time the relay listens
on every interface, whether the Python binary the agent's interpreter resolves to may
accept incoming connections (not yet observed on the Mac the relay was developed on; firewall
settings that allow signed software automatically may skip the prompt). The answer is
given at the Mac when the prompt appears; no command answers it. If it is denied, the
Mac's own `http://127.0.0.1:<port>/` should still work and the tablet should be unable to
connect; the choice can be changed later in the firewall's options in System Settings. A
`--bind 127.0.0.1` run, as the sample makes, is loopback only.

### install and uninstall

The store installs first: `python listensmith.py store install` makes the token every write
carries, and `install` refuses, writing and loading nothing, until that token reads.
`install` refuses a `relay.py` in a linked git worktree, since such a checkout is often
removed with its branch, and the agent would then run nothing. The music roots are each
`--music-root` given (`~` and a relative path made absolute), else linernotes' albums
folder; with neither it refuses, and so it does for a root that is not a folder. The
`.local` name is `--local-name`, lower-cased, else the Mac's `LocalHostName` from
`scutil --get LocalHostName`, lower-cased, with `.local`. A config already there keeps
its port and idle window. The config is then written, every value checked and the file
refused inside a git work tree, and the keep-alive agent `local.listensmith.relay` is
loaded through `launchd_agent`, confirmed by its read-back. It runs `relay.py serve` under
the interpreter `install` ran under and logs to `relay/logs/relay.{out,err}.log` in the
store's data folder. `uninstall` unloads it and removes its plist; the config stays.

### status

`status` checks the agent's plist and the config (either absent is "not installed", exit
2; a config that cannot be read cannot be judged, exit 2), then the agent (anything but
loaded needs attention), each music root (one that is not a folder needs attention), and
the token (unreadable needs attention). It prints the verdict, each reason, the page's
addresses, `http://<local_name>:<port>/` for the tablet and `http://127.0.0.1:<port>/`
on the Mac, then a table of rows, each music root's path with the home written as
`$HOME`. `--session-check` prints one line per reason, the home written as `$HOME`, and
nothing when healthy or when the plist is absent; a check that
fails is one line naming its type, never a traceback, and every git and launchctl call
is clamped to what remains of `SESSION_BUDGET_S`, so a hook run at the start of each
session stays quick.

## The config

`~/.config/listensmith/relay.toml`, which `install` writes. A missing file means the relay
is not installed.

| Key | Required | Rule |
| --- | --- | --- |
| `roots` | yes | A list of at least one absolute folder, the music the relay reads lyrics and art from. |
| `local_name` | yes | One lower-case DNS label ending `.local`, the name a page's `Host` header may carry. |
| `port` | no | What the contract's `check_defaults` accepts as `relay_port`, beside the store's port as `store_port` (its `store.toml`'s, else the contract default): 1024 to 49151, and not the store's; the contract's `relay_port` when unset. |
| `idle_after_seconds` | no | 60 to 86400; M14's five minutes when unset. |

The contract's check keeps every port below the ephemeral range macOS hands out to
outgoing connections, and the relay applies it to the port you write into the config as
to the default, as every tool checks its overrides
([contract.md](../contract/contract.md)).

The file is written atomically, mode 0600, in a 0700 folder, every string through the
store's `toml_string`. The work-tree check asks git about the file's folder, not the
file: git's `-C` cannot enter a file, and a file is in a work tree exactly when its
folder is.

## The endpoints

### Who may call what

| Route | Peer | `Host` | Else |
| --- | --- | --- | --- |
| `POST /1/submit-listens` | loopback | `127.0.0.1:<port>`, `[::1]:<port>` or `localhost:<port>` | 403 |
| every `GET` | a home network | an IP literal, or the configured `.local` name in any case, with `:<port>`; also `localhost:<port>` from loopback | 403 |

A read and a write each carry exactly one `Host`; none, or two, is refused as a `Host` the
relay does not know (for a write, as not its loopback origin). The two read refusals say
different things: a peer off the home networks gets "reads come from the home network
only", and a `Host` the relay does not know gets "reads name this relay by its address or
local name". `localhost` is accepted only from a loopback peer, so the page opens at
`http://localhost:<port>/` on the Mac itself while a home device must use the `.local`
name or an address.

The home networks are the three RFC 1918 blocks, IPv4 link-local, IPv4 loopback, `::1`,
`fe80::/10` and `fc00::/7`, written out rather than taken from `ipaddress`'s
`is_private`, which also counts the documentation and benchmarking ranges. An
IPv4-mapped IPv6 peer is judged as the IPv4 address it wraps. A name the relay was not
configured with is refused, which is what stops a page rebinding some name to a home
address, and an IP-literal `Host` must lie in the home networks too. A read is also
403 when any `Sec-Fetch-Site` it carries is other than `same-origin` or `none`
(`cross-site`, `same-site`, or a value a browser adds later), or when it carries an
`Origin` other than `http://` and its own `Host`, so another site's page open on a home
device, from a browser that sends `Sec-Fetch-Site`, cannot hold the stream's places.
A link from another site's page is refused too; open the page from a bookmark or by
typing its address. A read with neither header (an older browser, or curl) is allowed.
That gap was reviewed and accepted: on a browser that sends neither header, another
site's page can hold stream places, but cannot read anything, because each track's keys
are random and the browser keeps the answers from that page.

The write path then checks the token (401), the body length against the contract's
`MAX_LISTEN_SIZE` (413, or 400 for a missing or bad length or a `Transfer-Encoding`), and
the contract (400 with the findings). A Host or token refusal reads a body within the cap
first, so the client sees its answer rather than a reset; a peer refusal reads nothing, so
a peer off loopback cannot hold a thread by promising a body it never sends.
Success is 200 `{"status": "ok"}`. The server refuses to start with an empty or non-ASCII
token.

### A submission body

A body must be standard UTF-8 JSON that passes the contract. `NaN`, `Infinity` and
`-Infinity` are refused at decode, as the store refuses them: the contract's bounds never
reject `NaN`, and the page could not parse one. A valid `single` or `import` is refused
with "listens go to the store", after the contract check, the order the store uses for its
own mirror rule. The findings are the contract's `path: message` lines; they go back to the
client and never into a log, because they can quote client text.

### What each read answers

| Route | Answer |
| --- | --- |
| `/`, `/live/<file>` | One of `STATIC_FILES`, read once at start (a missing one stops the start), `Cache-Control: no-cache`; JS as `text/javascript`. Nothing else under `live/` is reachable. |
| `/events` | The current view at once, then each newer frame, then `: keepalive` after `KEEPALIVE_S` of quiet, until the page goes. Past `MAX_CLIENTS` open streams, 503. |
| `/lyrics/<key>` | `{"kind": "timed", "lines": [{"ms", "text", "words": [{"ms", "text"}]}]}`, `{"kind": "untimed", "text"}`, or `{"kind": "none"}`. Encoded once per resolved track (`Tracks.lyrics_body`) and reused, so many peers cannot each force a fresh encode of a large answer; the kept answer counts against the table's byte budget. |
| `/art/<key>` | The art bytes the track table holds, with their sniffed type and `Cache-Control: private, max-age=86400`; 404 when the track has none. |
| `/artist/<key>` | `{name, summary, page_url, photo, credit}`, the shape in *The artist the page receives*; 404 unless the view's `artist_panel` is true. |
| `/artist-photo/<key>` | linernotes' photo file, read through `rl_files` at the art cap and sniffed, with the art's cache header; 404 when absent or not an image. |

A key the table no longer holds answers 404. Every answer carries
`X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'self';
img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action
'none'` (`rl_resources.CSP`); JSON answers are `no-store`. Any method but GET and
POST is 405, a target that is not one leading `/` and a path is 400, and an HTTP/0.9
request is 400, answered as HTTP/1.0 so it carries the headers above.

### How many at once

The relay handles at most 64 connections at once (`MAX_CONNECTIONS` in `rl_server`),
since each open stream keeps a thread, and at most 16 of them may be event streams
(`MAX_CLIENTS` in `rl_events`). A connection past the first bound is closed without
an answer, and its slot comes back when a thread ends; a stream past the second is 503,
which the page retries on its own schedule ([live.md](../live/live.md)). Each read or
write on a request's socket waits at most `REQUEST_TIMEOUT_S`, so a silent client frees
its thread, and a request line with its headers must arrive within `HEADER_DEADLINE_S` in
all (`rl_serving`), so a client sending one byte per timeout cannot hold its slot either;
past it the connection closes unanswered. The deadline lifts once the headers are in, so
a body or a stream keeps the per-read timeout. One peer holds at most `MAX_PER_PEER`
connections (`rl_serving`), a peer being an IPv4 address (a mapped one counted with the
plain one), an IPv6 address under any zone, or this Mac's every loopback address
together. IPv6 is keyed by the full address, not its /64, because a home network's /64
holds every device on it; a device that takes a fresh address per connection escapes
`MAX_PER_PEER`, and the bound on it is `MAX_CONNECTIONS` with the loopback reserve. Off
loopback every answer but a live stream closes its connection, and a peer off loopback
may take all but `LOOPBACK_SLOTS` of the connections, so no flood from the network can
take every slot or block the scrobbler's write. The reserve protects that write against
network peers only: a local reader shares the loopback quota with it, bounded by the
header deadline.

### The log

One line per answer: the method (`GET`, `POST`, or `<other>`), the route class (`submit`,
`page`, `live`, `events`, `lyrics`, `art`, `artist`, `artist-photo`, or `<other>`), and the
status, as the store's is. An event stream whose page goes away ends quietly: the stream
catches the socket error and returns, since a tablet on Wi-Fi drops its stream routinely.
A client that vanishes mid-answer on any other route (a reset, a broken pipe, an abort) is
logged as `client gone <type>`, so an expected drop never reads as a fault. Any other unexpected exception is
`error <type>`, and a problem the track table or the fetch worker names is
`problem <class>`, through `rl_serving.problem_logger(log)`. No path, key, header, body,
artist, or title reaches the log.

## What the relay reads

### From the Mac's own files

| What | Where | Why |
| --- | --- | --- |
| The config | `~/.config/listensmith/relay.toml` | The roots, the `.local` name, the port, and the idle window. |
| The token | `~/.config/listensmith/token`, which the store makes | The write path's check (M10). |
| The store's config | `~/.config/listensmith/store.toml`, when present | Only its port, so the relay never takes it. |
| The contract's defaults | `contract/defaults.json` | The relay port and `stale_after_seconds`. |
| The playing file | `ls_file_path`, under a root | Its tags, its embedded pictures, its `.lrc` and `.txt` sidecars, and its folder's cover. |

A record's `ls_file_path` is client text, so it is refused unless it is absolute, has no
NUL byte, and resolves to a regular file below a root (M13). A `..` that climbs out, a
symlink pointing out, a directory, a FIFO, a missing file, and the root itself all refuse,
and a folder that merely shares a root's prefix is outside it. The comparison runs on the
real paths, so a root configured through a symlink confines exactly as its target does.

Every whole-file read goes through `rl_files.read_regular_capped`: it opens a file
once, read-only, without blocking, and without following a final symlink unless asked;
checks it is a regular file through that descriptor; reads at most its cap plus one byte;
and answers None past the cap or on any OSError, closing the descriptor every time.

### Tags

Only a SYLT frame in milliseconds is read, because lyricsmith writes milliseconds; one in
MPEG frames is skipped. Its lines come back in time order, each without the line breaks a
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
with no second copy. A refused read gives the whole file empty tags with `over_cap`, even
where mutagen catches the error. So whatever size a hostile file declares, reading its tags
reads at most the per-file budget, and the 32 MiB picture cap then applies to each picture
kept.

That budget bounds bytes read, not memory. What mutagen builds from them costs about 14
to 35 times the bytes read for a file of many tiny frames or entries, which is why the
budget is held to 64 MiB rather than the most an ID3 tag can declare. The bound applies to
each read, and reads run concurrently (loopback peers, whose writes resolve tracks, share
one `MAX_PER_PEER` of connections), so several reads may each cost that much at once.

mutagen inflates a compressed ID3 frame whole with `zlib.decompress`, which has no output
bound, so a tag of a few kilobytes could hold a frame of any size, in every format mutagen
reads ID3 frames from: MP3, TrueAudio, AIFF, WAVE, DSF and DSDIFF. Importing `rl_tags`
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
`unknown_format` and `bad_picture_block`, never a path or tag text.

### The `.lrc` reader

`rl_lrc` reads a track's `.lrc` file (M16). `read_lrc` gives None when the file is absent,
a symlink, not a regular file (a FIFO never blocks), unreadable, over 1 MiB
(`MAX_LRC_BYTES`), or not UTF-8; a UTF-8 BOM is dropped. `parse_lrc` takes the same line
stamps lyricsmith does, `[m:ss]` with an optional 1 to 3 digit fraction after `.` or `:`,
minutes up to 9 digits and seconds 0 to 59, expands a line with several stamps in place,
skips tags and `[offset:]`, and sorts by time with ties in file order. A text with no
timed line is untimed, verbatim.

Unlike lyricsmith, the enhanced-LRC word stamps are kept (H9). Each `<m:ss.ff>` starts a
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
`MAX_LINES` lines, `MAX_WORDS` words or `MAX_LYRICS_CHARS` characters of text. The last
bounds the answer rather than the objects: each copy of a line serializes its whole text
and every word's text, so a file within the other caps could still answer hundreds of
times its own size. The budget is a small multiple of the file cap in characters, counted
across every copy's text and words. The wire answer can be larger than the budget: the
JSON is written with `ensure_ascii`, which spells an astral character as two `\uXXXX`
escapes, 12 bytes, so up to 12 times the character budget.

### The lyrics order

| Order | Source | Rule |
| --- | --- | --- |
| 1 | `<stem>.lrc` with a timed line | Beats SYLT even where both exist (H8), since only the `.lrc` carries word stamps. |
| 2 | The file's SYLT | Line times only. |
| 3 | A stampless `<stem>.lrc` | Its whole text, untimed. |
| 4 | `<stem>.txt` | Its whole text, untimed. |
| 5 | The unsynced tag | ID3 USLT, MP4 `©lyr` or Vorbis `LYRICS`. |
| 6 | None | The artist panel's turn (M15). |

The `.txt` is read by `rl_lyrics.read_sidecar`, at 1 MiB and decoded as the `.lrc` is. A
sidecar that is a symlink, a FIFO, over the cap, or not UTF-8 is absent; one that exists
(`os.path.lexists`, a dangling symlink included) but reads as None is named by class,
`lrc_unreadable` or `txt_unreadable`. A blank sidecar is no lyrics, and no problem.

### Art

| Order | Source | Rule |
| --- | --- | --- |
| 1 | The file's tags | The first picture `read_tags` gives. |
| 2 | The file's folder | `cover`, `folder`, then `front`, each as `.jpg`, `.jpeg`, then `.png`, matched without regard to case. A cover that is a symlink, not a regular file, over the cap, or not an image is skipped for the next. |
| 3 | linernotes | `ln_read.cover_for` by catalog ID, then artist and album (P7), when no file was read: a stream, or a path the roots check refused or that is missing. A file that was read never falls through to it, even with no art of its own. |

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
| `ln_read.cover_for` | A stream's held cover (P7). |
| `ln_read.artist_info` | A lyricless track's artist: summary, page link, photo, and credit (M15). |
| `ln_read.fetch_now` | A fetch for an artist linernotes holds nothing for, on the fetch worker ([linernotes.md](../linernotes/linernotes.md), "The read API"). |
| `ln_paths.paths_for` | linernotes' file locations under the home folder, which the track table reads through. |
| `ln_host.real_fetch` | The one fetcher `serve` hands the fetch worker, unless `--no-fetch`. |
| `ln_overrides.OverrideError` | A broken overrides file, which `art_for` and the track table let out and log by class. |

### From the store

The relay shares the store's token and its config rules, never its data.

| Call | What it gives |
| --- | --- |
| `store_token.token_path`, `store_token.read_token`, `store_token.TokenError` | The write token the scrobbler and the relay share (M10), and its refusal. |
| `store_config.config_path`, `store_config.read_document`, `store_config.parse_document` | The store's configured port, which the relay's must differ from. |
| `store_config.check_path`, `store_config.outside_every_repository`, `store_config.require_utf8` | The path rules: UTF-8, absolute, outside every git work tree. |
| `store_config.make_private_folder`, `store_config.toml_string`, `store_config.FILE_MODE` | An owner-only folder, a TOML string, and the config's file mode. |
| `store_config.ConfigError` | A refusal from any of these, printed as one `ERROR:` line. |

`Resolved.artist` stays linernotes' `ArtistInfo`. The server serializes it for the page as
follows; this is *The artist the page receives*.

| Page key | `ArtistInfo` field |
| --- | --- |
| `name` | `name` |
| `summary` | `summary`, or null |
| `page_url` | `page_url`, or null |
| `photo` | whether `photo` is a path, so the photo route answers |
| `credit` | `credit`'s `author`, `license` and `source_url`, or null when `credit` is None |

`FetchWorker` runs one daemon thread over a bounded queue, calling `ln_read.fetch_now`
with the one fetcher it was built with, so MusicBrainz's pacing holds across calls
([linernotes.md](../linernotes/linernotes.md), "The read API").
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

## How a view is made

### The feed state

`rl_feed` is the feed state as a pure state machine: no threads, no I/O and no clock of
its own. `Feed(stale_after_s=..., idle_after_s=...)` takes the contract's
`stale_after_seconds` and the config's `idle_after_seconds`.

| # | Call | What it does |
| --- | --- | --- |
| 1 | `accept(record, now)` | Keeps the record as its player's newest, with `now`, the relay's time of arrival. An event from any player makes it the followed one. |
| 2 | `advance(now)` | The only call that hands over: a followed player gone idle (stopped, or silent for `idle_after_s`) hands over to the player with the newest event whose record is `playing` or `buffering` and not stale, if any. |
| 3 | `shown(now)` | `idle`, `paused`, `stale` or `playing` for the followed player: `idle` once it stopped or has been silent for `idle_after_s`, else `paused` for a paused record, else `stale` once silent past `stale_after_s`, else `playing`. A pure computation. |
| 4 | `followed()` | The followed player's newest record, or None before any arrives. A pure read. |

An event (`is_event`) is a player's first record, a new `ls_play_id`, a change into
`playing`, or a position more than `SCRUB_TOLERANCE_S` from where the previous record
predicts. A change from `buffering` back to `playing` counts, so a player recovering from
a buffering blip takes the display. `position_at(record, now)` is that prediction (C2):
playing and buffering records run forward at their rate, capped at a known duration and
never backward; paused and stopped ones hold.

A record is aged on the relay's clock, from its arrival, never from `ls_measured_at`, so
the Mac's clock and the relay's never mix; `measured_at` is read only to predict a
position on the Mac's own clock. The newest record to arrive replaces its player's
previous one. A `buffering` record shows as `playing`, goes stale like one, and is handed
over to like one.

The feed holds at most `MAX_PLAYERS` players: past it the oldest by event order is
dropped, never the followed one, and `advance` forgets every idle player but the followed
one, so a later record from it counts as a first one and takes the display. A player
dropped past the bound while still playing likewise retakes the display on its next
record. `players()` names those held, and `arrival_of` answers when each one's newest
record arrived, the one source of arrival times the relay rebases positions by.

### The track table

A track's identity is `("file", ls_file_path)` for a local file, else `("stream", catalog ID
or "", artist, album or "", title)`. Its first record is read in full and every later one
answers from the table: the file path is confined by `resolve_inside`, then the tags, the
lyrics, and the art are read, and the artist only when there are no lyrics. A path refused
or missing reads no file at all and looks the art up as a stream would, so a cover
linernotes holds still shows. The table holds the `CAPACITY` tracks resolved most recently,
and no more than `HELD_BUDGET_BYTES` of their art and encoded `/lyrics` answers together,
since either can be tens of megabytes for one track: past either bound the least recently
resolved tracks drop, though the newest always stays. A kept answer is read without a lock,
and each track encodes its own under a lock of its own, so one track's encode never holds up
another's answer. Each is held under a key of `k_` and 16 random hex digits; a key it has
dropped answers None. One lock guards the table, and the files are read outside it.

`refresh_artist(name)` re-reads linernotes for every held lyricless track by that artist
and answers the keys whose artist changed, which the caller pushes as fresh `now` events.
When linernotes refuses that read, the class is named and every track stays as it was.
`artist_panel` is true only for a track with no lyrics whose artist holds a summary, a
page link, or a photo, so an artist held as `review` or `no_match`, with nothing to show,
leaves the page on large art alone.

Every failure goes to `on_problem` by class only, never by a path, artist or title:
each tag problem, the two sidecar classes, and the type name of linernotes'
`OverrideError` or a sqlite error. After either of those the track resolves without
the part that failed; any other exception propagates.

### The view and when it is pushed

`Relay` settles the feed at the relay's time on every call (`Feed.advance`), resolves the
followed record's track when it is a new one, and builds the `View`. Its `position_s` is
the record's position advanced by the time since the record arrived, on the relay's clock.
`submit` and the one-second `tick` push a `now` frame only when the shown state, the
followed record or its track info changed: a heartbeat of the followed player pushes a
fresh position, another player's heartbeat pushes nothing, and a hand-over between two
playing players pushes although the shown state stays `playing`. `current_view`, which a
new stream receives first, pushes nothing. `submit` reads a new track's files before it
takes the relay's lock, so a slow first read holds up neither the tick nor a new
page; a stop reads none.

On each new play of the followed player (a new play ID, or a new track) of a lyricless
music track whose artist linernotes holds nothing for, or holds as `failed`, the artist
goes to the fetch worker, so a failed artist is retried on its next new play, no sooner.
`on_artist_held`, the worker's `on_done`, re-reads the artist's lyricless tracks and
pushes when the followed track's view changed.

The hub keeps only the newest unread frame per page, so a slow tablet skips and never
queues. `serve_until_stopped` runs the tick thread (one bad tick is logged by type and the
ticks go on), and on SIGTERM or SIGINT calls `Relay.close`, which closes the hub, ending
every stream at once, and stops the fetch worker, then closes the socket. A start that
cannot bind calls it too.

### The view samples

`live/fixtures/views/` holds one invented `now` event per shown case. The relay's suite
proves each is `view_json` of the view its fixtures build, so the page's tests read the
relay's real output shape.

## Personal data

Real listens, artists, titles, paths, lyrics, and images never enter this folder:
every one in a test, fixture or sample is invented, and the audio and images the tests
and the sample need are generated at run time.

What reaches the home network is what is playing, to any home-network peer with no token
(M12): the artist, title, album, duration, and media type in each `now` event, the
position and state, the lyrics, the art, and the artist panel's summary, link, photo, and
credit. Anyone on the home Wi-Fi who opens the page sees it. No file path, listen history
or play count leaves the Mac by the relay: a page URL carries an opaque key, and the
listen store is never read. The log holds route classes, statuses, and failure classes,
never content.

What leaves the house is linernotes' doing, not the relay's: an artist fetch hands
linernotes the artist's name and the album title, which it compares on the Mac with what
MusicBrainz returns, and what goes out is what linernotes' own *What leaves the Mac*
section lists ([linernotes.md](../linernotes/linernotes.md)). `serve --no-fetch` sends
nothing.

## Known limits

- **No HTTPS.** The page is plain `http`, so the tablet's browser offers no screen Wake
  Lock and the tablet's own settings keep it awake ([live.md](../live/live.md)). HTTPS
  with a self-signed certificate is not built.
- **One layout.** Art sits left and lyrics right; a second layout, full-screen art behind
  the lyrics, is not built. Idle is a plain dark screen.
- **No pinning to a player.** Every page follows the newest event (H7); pinning a page to
  one player is not built.
- **Symlinked folder covers are skipped.** A folder cover is never followed through
  a symlink, so a library whose cover files are symlinks gets embedded art or the
  placeholder.
- **No reordering by player clock.** Arrival order wins, so a delayed older record from one
  player could replace a newer one; one Mac posting in sequence never does this.

## Modules

The modules under `src/` carry the `rl_` prefix, because linernotes' and `cover_art`'s
modules share `sys.path` with them.

| Module | Job |
| --- | --- |
| `rl_libs` | Puts the shared libraries and linernotes' `src/` on `sys.path`, then imports `ln_libs`, which adds the store, the contract and `cover_art`. |
| `rl_types` | The value types (`NowRecord`, lyrics, art, `TrackInfo`, `View`) and `view_json`, the object a `now` event carries. |
| `rl_host` | Every process-level fact (home, uid, interpreter, script, wall clock, launchctl, git runner, streams) behind one injectable `Host`. |
| `rl_config` | `relay.toml`, read, checked and written. |
| `rl_record` | A submission body into a `NowRecord`, or the contract's findings. |
| `rl_lrc` | The `.lrc` reader. |
| `rl_feed` | The feed state. |
| `rl_roots` | `resolve_inside`, the roots check. |
| `rl_files` | `read_regular_capped`, and `sniff`, an image's type from its first bytes. |
| `rl_tags` | `read_tags`: SYLT, the unsynced lyrics and the embedded pictures, through mutagen. |
| `rl_capped` | `CappedReader`, the capped file view mutagen reads through, and `BoundedZlib`, its bounded inflate. |
| `rl_art` | `art_for`, P4's order. |
| `rl_lyrics` | `lyrics_for`, H8 and H10's order. |
| `rl_tracks` | `Tracks`, the track table. |
| `rl_fetch` | `FetchWorker`, the artist fetch. |
| `rl_net` | Who may reach the relay: the home networks, and the `Host` each path accepts (M10, M12). |
| `rl_events` | SSE framing, and the hub that hands every live page the newest frame (H6). |
| `rl_relay` | `Relay`: records in, one view out, pushed when it changes. |
| `rl_resources` | The page's files, read at start, and the JSON `/lyrics/<key>` and `/artist/<key>` answer. |
| `rl_server` | The HTTP server, its routes, its log, and `serve_until_stopped`. |
| `rl_serving` | The connection bound, the bind fallback, the log line writer, the tick thread, and the stop signal. |
| `rl_routes` | Each route's path, and the class a request is routed and logged as. |
| `rl_cli` | What each command does; `serve` builds the relay and opens its server. |
| `rl_agents` | The agent's plist, `install` and `uninstall`. |
| `rl_status` | `status`'s checks, its lines, and the session-start lines. |

`test_relay.py` runs every suite under `tests/`, with a floor per file so a suite that
stops loading cannot pass unseen. From the repository root, `python relay/test_relay.py`
runs them all.
