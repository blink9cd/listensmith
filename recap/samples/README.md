# Recap hand-verification sample

From `recap/samples/`, run `make_sample.py` to build an invented `sample_listens.sqlite3`
and render `recap.md`, `recap.json`, and `recap.html` for hand-verification:

```bash
OUT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/recap-sample.XXXXXX")"
python make_sample.py --out-dir "$OUT_DIR"
```

| Option | Required | Default | Meaning |
| --- | --- | --- | --- |
| `--out-dir` | yes | — | Directory to write `sample_listens.sqlite3`, `recap.md`, `recap.json`, and `recap.html`. |
