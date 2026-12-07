# relay samples

A hand check of the relay: an invented library, a loopback relay on a temporary `HOME`,
and invented `playing_now` records posted to it in order, so the live page can be watched
going through each state. Nothing here reads the real library, the real `HOME` or
launchd, nothing is installed, and the relay runs with `--no-fetch`, so nothing leaves the
Mac. Every artist, title, album, lyric, path and image is invented, and the
audio and the cover are generated at run time, so no binary is committed.

| # | File | What it is |
| --- | --- | --- |
| 1 | [`make_library.py`](make_library.md) | Writes the library: one album, three silent tracks, a `cover.png`. |
| 2 | [`relay_replay.py`](relay_replay.md) | Starts the relay on `127.0.0.1` and posts the records, a pause before each. |
| 3 | `records/` | The six records, posted in name order. Each path starts `/sample-library`, which `relay_replay.py` replaces with the library folder. |

## Run it

From the repository root, with the venv's Python (3.12 or newer, set up as the root
README's *Install* says) as `python` and a free port from 1024 to 49151 (not the store's),
make a scratch folder for the library, then run:

```bash
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/relay.XXXXXX")"
python relay/samples/make_library.py --out "$SCRATCH/lib"
python relay/samples/relay_replay.py --library "$SCRATCH/lib" --port 47961
```

`relay_replay.py` prints `page: http://127.0.0.1:47961/` once the page answers. Open it in a
browser on this Mac before the first pause ends (`--pause-seconds`; `--help` shows its
default). Each record's answer prints as `posted <file>: 200`. After the last one
the relay keeps serving until Ctrl-C (or for `--hold-seconds`), then stops, and
`relay_replay.py` prints `relay stopped (exit 0)`. The relay's own log lines (`POST submit 200`,
`GET events 200`) print beside them. A line `client gone ConnectionResetError` is normal:
the relay logs it whenever a page reader goes away, such as a browser tab reloaded or
closed, and it may print several times during the run.

When the relay has stopped, remove the scratch folder, since nothing else does:

```bash
rm -rf "$SCRATCH"
```

## What to watch for

| # | Record | The page shows |
| --- | --- | --- |
| 1 | `01-first-track-plays.json` | "Harbor Lights at Noon" by The Paper Lanterns, the teal-to-amber cover beside its lyrics. The lines light in time from two seconds in, and inside each line the words light one by one: the `.lrc` carries word stamps. |
| 2 | `02-first-track-pauses.json` | The same track, paused at 8.5 seconds: the lyrics stop moving. |
| 3 | `03-first-track-resumes.json` | Playing again from 8.5 seconds, the lyrics moving on. |
| 4 | `04-second-track-plays.json` | "Lanterns Over the Breakwater": lines lit in time, but whole lines only, since its lyrics are a SYLT frame. |
| 5 | `05-third-track-plays.json` | "Tidewater Interlude", which has no lyrics: the cover alone. No artist panel appears, because `--no-fetch` fetches no artist info. |
| 6 | `06-player-stops.json` | The player stopped: the page goes idle at once. |

The same frames can be read without a browser:
`curl --noproxy '*' -N http://127.0.0.1:47961/events` prints one `event: build` naming
the page's files, then one `event: now` per change, the current view first.

## What the check does not cover

The relay binds `127.0.0.1` here, never every interface, so the tablet's view by the
Mac's `.local` name and the dual-stack bind are not exercised; `relay status` names both
addresses once the relay is installed. The artist panel needs linernotes' data and a
fetch, which this sample leaves out on purpose.
