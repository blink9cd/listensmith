# Samples

A hand check of `monitor status` that touches nothing real, and the shape of the
settings `monitor install` writes. `install` and `build` are not sampled: one loads a
login agent and the other needs a signing identity, and both are covered by the suites'
fakes instead.

| File | What it is |
| --- | --- |
| `settings.json` | The settings `install` writes, with each path a placeholder; `scrobbler` is left out when `install` had none. See *The settings* in `monitor.md`. |
| `expected/status-not-installed.txt` | What `status` prints on a home with no Monitor installed. |
| `expected/status-not-installed.json` | What `status --json` prints for the same home. |

From the repository root, with the venv's Python (3.12 or newer, set up as the root
README's *Install* says) in `PY`, run each form on a fresh, empty temporary home. Unless
the agent is switched off in launchd, `status` sees no agent plist there and exits 2,
"not installed":

```bash
PY=python
SAMPLE="$(mktemp -d "${TMPDIR:-/tmp}/monitor.XXXXXX")"
HOME="$SAMPLE" "$PY" listensmith.py monitor status | diff - monitor/samples/expected/status-not-installed.txt && echo same
HOME="$SAMPLE" "$PY" listensmith.py monitor status --json | diff - monitor/samples/expected/status-not-installed.json && echo same
rm -rf "$SAMPLE"
```

Each `diff` prints nothing and each command prints `same`. The home is left empty:
`status` writes nothing.
