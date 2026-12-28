# Samples

A hand check of the store that touches nothing real. Every command below runs with
`HOME` set to a fresh temporary folder, so the config, the token and the database are
made there and nowhere else, and no agent is loaded. The records it imports are the
contract's invented samples: no real listen is ever committed.

From the repository root, with the venv's Python (3.12 or newer, set up as the root
README's *Install* says) in `PY`, make one scratch folder that holds every fresh home
below, so one line removes them all at the end:

```bash
PY=python
SAMPLE="$(mktemp -d "${TMPDIR:-/tmp}/store.XXXXXX")"
HOME="$(mktemp -d "$SAMPLE/home.XXXXXX")" "$PY" listensmith.py store import --path contract/samples/valid
```

Its output must equal `expected/import-summary.txt`, line for line, and it exits `1`:
the three `playing-now-*` records are refused, because a now-playing record belongs to the
relay, not the store. Every other record goes in, and the baseline is loaded. The
expected file was made once by running that command and reading each line before it was
committed; each line names an invented sample file and never a listen's content.

To compare in one step:

```bash
HOME="$(mktemp -d "$SAMPLE/home.XXXXXX")" "$PY" listensmith.py store import --path contract/samples/valid | diff - store/samples/expected/import-summary.txt && echo same
```

## The other commands, by hand

`install --help` shows every option `install` takes and what leaving each out means:

```bash
"$PY" listensmith.py store install --help
```

`export` in a fresh home refuses, exit `2`, because no destination is set,
and says how to set one:

```bash
HOME="$(mktemp -d "$SAMPLE/home.XXXXXX")" "$PY" listensmith.py store export
```

It prints:

```text
ERROR: no export destination is set; set one with `python listensmith.py store install --export-destination DIR`
```

Never run `install` itself as a hand check: it loads both agents into the real launchd.

`status` reads the result. In a fresh home it exits `2`, "not installed", because no
server plist exists there; `status --session-check` prints nothing there and exits `0`:

```bash
HOME="$(mktemp -d "$SAMPLE/home.XXXXXX")" "$PY" listensmith.py store status
```

Each `mktemp -d` makes a new folder, so a run that should see an earlier one's store sets
`HOME` to one folder once and reuses it. When you are done, remove the scratch folder and
every home in it, since nothing else does:

```bash
rm -rf "$SAMPLE"
```
