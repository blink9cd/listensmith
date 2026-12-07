# Samples

A hand check of linernotes that touches nothing real. Every command below runs with `HOME`
set to one fresh temporary folder, so the config, the cache, the photos and the overrides
are made there and nowhere else. No request leaves the machine: `replay.py` answers each
URL from `responses/index.json` and refuses any other, and no agent is loaded. Every
artist, album, ID, URL path, summary and credit is invented.

| File | What it is |
| --- | --- |
| `make_albums.py` | Writes the albums folder: three invented artists' tagged (titles included), empty `.mp3` files, made at run time, so no binary is committed. |
| `replay.py` | Runs `bulk`, `review`, `show` or `override` through `linernotes.main` with a fixed clock and a fetch that answers from `responses/`. |
| `responses/` | The invented MusicBrainz, Wikidata and Wikipedia answers (artists, album notes and song notes), and `index.json`, which maps each request URL to its file. |
| `expected/` | What each command below prints, made once by running it and read line by line before it was committed. |

The three artists take linernotes' three artist paths: The Glass Orchards carry a tagged
MusicBrainz artist ID, so they are sure without a search and get a summary and a photo;
Marigold Static's search gives one candidate whose album matches, so they are sure by
the album match, with no Wikipedia link; Velvet Orchard's gives two candidates that both match,
so they wait for review. Album notes follow each sure artist: The Glass Orchards' Harbor
Lights gets its year, two tracks and a summary, Marigold Static's Night Transit its year and
one track with no Wikipedia link, and Velvet Orchard's Low Tide waits for its artist. Song
notes follow the albums, each matched among its album's release tracks: Lantern Tide gets
its writers, producer, featured singer and a summary through its work, Copper Morning and
Quiet Engines their few credits and no summary, and Slow Current waits for its artist.

From the repository root, with the venv's Python (3.12 or newer, set up as the root
README's *Install* says) in `PY`, set the folder once and reuse it, because `review`,
`show`, and `override` read what `bulk` wrote:

```bash
PY=python
SAMPLE="$(mktemp -d "${TMPDIR:-/tmp}/linernotes.XXXXXX")"
HOME="$SAMPLE" "$PY" linernotes/samples/make_albums.py --out "$SAMPLE/Albums"
HOME="$SAMPLE" "$PY" linernotes/samples/replay.py --home "$SAMPLE" --albums "$SAMPLE/Albums" --command bulk | diff - linernotes/samples/expected/bulk.txt && echo same
HOME="$SAMPLE" "$PY" linernotes/samples/replay.py --home "$SAMPLE" --command review | diff - linernotes/samples/expected/review.txt && echo same
HOME="$SAMPLE" "$PY" linernotes/samples/replay.py --home "$SAMPLE" --command show --artist "The Glass Orchards" | diff - linernotes/samples/expected/show.txt && echo same
HOME="$SAMPLE" "$PY" linernotes/samples/replay.py --home "$SAMPLE" --command override --artist "Velvet Orchard" --mbid 00000000-0000-4000-8000-000000000003 | diff - linernotes/samples/expected/override.txt && echo same
```

Each prints `same`, and each command exits `0`. What to read in each:

- `bulk.txt`: each artist's line as it finishes, then each album's, then each song's
  (`artist / title`, its credit count and whether it has a summary: Quiet Engines one
  credit, Copper Morning none, Lantern Tide four and a summary; the skipped song prints no
  line), then the artist counts
  (two sure and one review), the album counts (two sure, one skipped for its artist) and
  the song counts (three sure, one skipped for its artist).
- `review.txt`: Velvet Orchard's two candidates with their disambiguations and the album
  each matched, and the exact `override` command that answers each, every value given as
  `--option=<quoted value>` so a name starting with `-` still parses.
- `show.txt`: The Glass Orchards' summary, page, photo (a path inside the data folder) and
  the photo's credit, the photographer's name taken from the credit's HTML.
- `override.txt`: the review answered with the first candidate's MBID, and what fetches the
  artist with it next. The ruling is saved in the temporary home's overrides file and the
  artist's review row is cleared, so a `review` run afterwards prints `nothing to review`.

To go on by hand, answer the review with another of the commands `review` printed, run with
`HOME="$SAMPLE"` and `"$PY" linernotes/linernotes.py` in place of
`python listensmith.py linernotes`. Do not run `bulk` or `fetch` that way afterwards: the
real script would fetch from the real services. Never run `install` as a hand check: it
loads the agents into the real launchd.

When you are done, remove the temporary home, since nothing else does:

```bash
rm -rf "$SAMPLE"
```

`test_replay.py` runs these same commands and compares the same files, so a change
that alters the output fails the suite until `expected/` is regenerated and read again.
