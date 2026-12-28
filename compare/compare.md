# listensmith compare

Privacy-safe `taste-card.json` export, multi-source taste comparison (local store,
friend’s taste card, public Last.fm username, or public ListenBrainz username), and
offline SVG share cards (3×3 / 5×5 album collages and 9:16 Listening Receipts).

## Usage

```text
python listensmith.py compare export [--store PATH] [--label NAME] [--top N] [--out FILE]
python listensmith.py compare match --right PROFILE [--left PROFILE] [--store PATH] [--api-key KEY] [--top N] [--format text|json|html] [--out FILE]
python listensmith.py compare collage [--store PATH | --card FILE] [--grid 3|5] [--title TEXT] [--out FILE]
python listensmith.py compare receipt [--store PATH | --card FILE] [--title TEXT] [--top N] [--out FILE]
```

## Options

| Option | Command | Required | Default | Meaning |
| --- | --- | --- | --- | --- |
| `--store PATH` | `export`, `match`, `collage`, `receipt` | no | configured store (`~/.local/share/listensmith/listens.sqlite3`) | Path to `listens.sqlite3`. |
| `--label NAME` | `export` | no | `My Library` | Display label stamped onto the taste card. |
| `--top N` | `export`, `match`, `receipt` | no | `50` (`export`), `10` (`match`, `receipt`) | Maximum entries per ranked list. |
| `--left PROFILE` | `match` | no | `store` | Left profile (`store`, `lastfm:USER`, `listenbrainz:USER`, or file path). |
| `--right PROFILE` | `match` | yes | none | Right profile (`store`, `lastfm:USER`, `listenbrainz:USER`, or file path). |
| `--api-key KEY` | `match` | no | `$LASTFM_API_KEY` | Last.fm API key when comparing against `lastfm:USER`. |
| `--format` | `match` | no | `text` | Output format: `text` (Markdown), `json`, or `html` (offline Blend card). |
| `--card FILE` | `collage`, `receipt` | no | none | Taste-card JSON file to render instead of reading the store. |
| `--grid` | `collage` | no | `3` | Collage grid dimensions: `3` (3×3) or `5` (5×5). |
| `--title TEXT` | `collage`, `receipt` | no | auto / `LISTENSMITH RECEIPT` | Header title rendered on the SVG. |
| `--out FILE` | `export`, `match`, `collage`, `receipt` | no | stdout | Write output atomically to `FILE`. |

## Privacy

`taste-card.json` (`listensmith.taste-card.v1`) contains only display label, total play
count, and top artist/album/track counts—never timestamps, file paths, or device IDs.
Collage and receipt SVGs render 100% offline with zero external requests.

## Prerequisites and exit codes

Requires Python 3.12+ and an existing store or taste-card JSON file.

- `0`: command succeeded.
- `2`: invalid arguments, unreadable store/card, or public profile fetch error.

## Hand-verification samples

See [samples/README.md](samples/README.md).
