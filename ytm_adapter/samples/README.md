# ListenSmith YouTube Music Adapter Samples

Hand-verification sample input and expected contract-compliant output for `ytm_adapter`. All track, artist, album, and video ID values are fictional placeholders.

## Files

- `sample_snapshot.json`: a representative raw playback snapshot as emitted by `extension/content.js` (including `playbackRate`).
- `sample_records.json`: the corresponding `single` and `playing_now` ListenSmith contract records produced by `extension/src/records.js` (with and without video ID, plus optional `ls_device` / `ls_device_type` variants).

## Hand Verification

From `ytm_adapter/`, emit fresh sample records directly from the JavaScript record builders and compare their output against `samples/sample_records.json`:

```bash
python -c "import json, ytm_adapter; print(json.dumps(ytm_adapter.emit_sample_records(), indent=2))"
```
