# Listensmith importers hand-verification samples

Invented-artist sample exports for all four history sources (zero real listens or PII).

Run each command from the repository root against a temporary store:

```bash
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ls-importers-sample.XXXXXX")"
STORE="$TMP_DIR/ls-sample.sqlite3"
python listensmith.py import spotify --input importers/samples/spotify/Streaming_History_Audio_2025_0.json --store "$STORE"
python listensmith.py import lastfm --input importers/samples/lastfm/recent_tracks.json --store "$STORE"
python listensmith.py import apple-music --input "importers/samples/apple_music/Apple Music Play Activity.csv" --store "$STORE"
python listensmith.py import ytm --input importers/samples/ytm/watch-history.json --store "$STORE"
python listensmith.py recap --store "$STORE" --year 2025
rm -rf "$TMP_DIR"
```

Each import should report `1 accepted, 0 repeats, 0 conflicts, 0 refused`, and re-running
any of them should report `0 accepted, 1 repeats`.
