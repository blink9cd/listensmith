# ListenSmith Windows Tray Samples

Hand-verifiable sample contract files for `tray/` using placeholder
`C:\Example\...` paths and zero personal data.

## Files

- `settings.json`: format-1 `tray_kit` settings with `left_click_action` bound to
  `Open ListenSmith…`, `open_url` bound to loopback `http://127.0.0.1:47832`, and
  `Check status now` running `tray.py --mode check`.
- `tray.json`: format-1 status file showing an informational paused service row (`info`)
  and an unseen media player finding (`finding`).
- `page-app.json`: format-1 `PageAppWindow` action manifest pinning all 24
  backend actions and allowing `.html` for `open-file`.

## Hand Verification

Validate `settings.json` against `tray_kit` from the repository root:

```powershell
python -c "import json, sys; sys.path.insert(0, 'tray_kit'); import tray_kit; tray_kit.validate_settings(json.load(open('tray/samples/settings.json', encoding='utf-8')), expected_job='local.listensmith.tray'); print('OK')"
```
