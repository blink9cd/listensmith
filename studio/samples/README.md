# Studio hand-verification

Start Listensmith Studio against a temporary store and config directory from the
repository root:

```bash
TMP_STUDIO="$(mktemp -d "${TMPDIR:-/tmp}/ls-studio.XXXXXX")"
python listensmith.py studio serve --port 47833 --store "$TMP_STUDIO/listens.sqlite3" --config-dir "$TMP_STUDIO/config"
```

Open `http://127.0.0.1:47833/` (or run `python listensmith.py studio open --print-only`):

1. **Import History tab:** upload `importers/samples/spotify/Streaming_History_Audio_2025_0.json`
   and confirm `1 parsed, 1 accepted`.
2. **Metadata Cleanup tab:** click **Scan Store**, review suggested rules, apply selected,
   and test **Undo** in the **Applied Corrections & Undo** section.
3. **Discover & Deep Cuts tab:** switch across **On This Day**, **Forgotten Favorites**,
   **Album Sessions**, and **Skip Rate**.
