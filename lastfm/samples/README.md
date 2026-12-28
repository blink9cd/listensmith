# Listensmith Last.fm hand-verification

Test offline obscurity/genre stats and outbound bridge dry-run without any network call
using the `insights` invented-artist sample dataset from the repository root:

```bash
TMP_HOME="$(mktemp -d "${TMPDIR:-/tmp}/ls-lfm-sample.XXXXXX")"
HOME="$TMP_HOME" python listensmith.py store import --path insights/samples/sample_listens.json
HOME="$TMP_HOME" python listensmith.py lastfm stats
HOME="$TMP_HOME" python listensmith.py lastfm bridge --lb-token demo-placeholder --dry-run
rm -rf "$TMP_HOME"
```

`lastfm stats` reports `0/4 artists (0.0%)` when uncached, and `lastfm bridge --dry-run`
lists pending counted plays without sending any HTTP request.
