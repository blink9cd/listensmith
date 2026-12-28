# listensmith YouTube Music Adapter Samples

Hand-verification sample input and expected contract-compliant output for `ytm_adapter`.

## Files

- `sample_snapshot.json`: a representative raw playback snapshot as emitted by `extension/content.js`.
- `sample_records.json`: the corresponding `playing_now` and `single` listensmith contract records produced by `extension/src/records.js`.

## Hand Verification

From `ytm_adapter/`, emit fresh sample records directly from the JavaScript record builders and compare their structure against `samples/sample_records.json`:

```bash
python -c "import json, ytm_adapter; print(json.dumps(ytm_adapter.emit_sample_records(), indent=2))"
```
