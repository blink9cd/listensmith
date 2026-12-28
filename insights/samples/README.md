# Listensmith insights hand-verification samples

Invented-artist sample ListenBrainz `import` record exercising every `listensmith insights`
command (zero real listens or PII).

Run from the repository root against a temporary store:

```bash
TMP_HOME="$(mktemp -d "${TMPDIR:-/tmp}/ls-insights-sample.XXXXXX")"
HOME="$TMP_HOME" python listensmith.py store import --path insights/samples/sample_listens.json
HOME="$TMP_HOME" python listensmith.py insights cleanup
HOME="$TMP_HOME" python listensmith.py insights on-this-day --date 2025-03-15
HOME="$TMP_HOME" python listensmith.py insights forgotten --date 2026-06-01 --min-plays 4 --quiet-days 365
HOME="$TMP_HOME" python listensmith.py insights albums
HOME="$TMP_HOME" python listensmith.py insights skips --min-attempts 3
rm -rf "$TMP_HOME"
```
