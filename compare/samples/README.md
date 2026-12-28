# Listensmith compare hand-verification samples

Invented-artist taste card (`friend_taste_card.json`, zero real listens or PII) for
offline Blend matching and SVG rendering from the repository root:

```bash
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ls-cmp-sample.XXXXXX")"
HOME="$TMP_DIR" python listensmith.py store import --path insights/samples/sample_listens.json
HOME="$TMP_DIR" python listensmith.py compare match --right compare/samples/friend_taste_card.json
HOME="$TMP_DIR" python listensmith.py compare collage --grid 3 --out "$TMP_DIR/ls-collage.svg"
HOME="$TMP_DIR" python listensmith.py compare receipt --out "$TMP_DIR/ls-receipt.svg"
rm -rf "$TMP_DIR"
```
