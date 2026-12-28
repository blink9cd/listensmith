# Tray contract samples

A fake tool's pair of files for the tray contract in `../tray_contract.md`. The C# tray app's
tests and the Python tray half's tests load them, and a human can read them against the
expected result below to check either half by hand. Every path is an obvious
`C:\Example\...` fake; nothing here names a real machine.

## Files

- `settings.json`: the tool's settings, `format` 1, naming `tray.json`'s key `items` as its
  attention key, a 90 minute stale bound, two pages, and the login job
  `local.example.tray`.
- `tray_layout.json`: the tool's Windows tray layout file for the Python half
  (`load_layout`), holding `%LOCALAPPDATA%`-relative `data_dir` and `install_dir` paths
  paired with `settings.json`.
- `tray.json`: the tool's state file, `format` 1, a fixed `built` timestamp, one key the
  tray ignores, and eight items, one per severity the contract names plus one it does not.
- `tray_format2.json`: a newer `format` 2 file.
- `tray_format_string.json`: `format` is the string `"1"` instead of a JSON integer.
- `tray_built_no_offset.json`: `built` has no UTC offset.
- `tray_missing_attention_key.json`: the attention key (`items`) is missing.
- `tray_non_array_attention.json`: the attention key (`items`) is an object instead of an
  array.
- `tray_bad_items.json`: a well-formed file whose items include broken elements.

Each tray file is read with `settings.json` (attention key `items`, stale after 90 minutes).

## What a tray shows for them

Read as of a moment within 90 minutes of `built` (a test injects that clock), the tray shows
all eight rows, with these lights:

| Item severity | Light | Counted |
| --- | --- | --- |
| `bad` | failed | yes |
| `failed` | failed | yes |
| `warn` | attention | yes |
| `attention` | attention | yes |
| `unknown` | unknown | yes |
| `finding` | finding | yes |
| `info` | none | no |
| `sparkly` | unknown | yes |

That is seven counted items, and the worst light is failed. Read more than 90 minutes after
`built`, the stale file adds one more attention item, for eight counted.

## What a tray shows for the malformed files

Each whole-file defect below shows exactly one row, light unknown, counted (one counted,
tray light unknown), whatever the clock: no items are shown, and no stale row is added.

| File | Single defect | Expected rows | Tray light | Counted |
| --- | --- | --- | --- | --- |
| `tray_format2.json` | `format` is `2` (above `1`) | 1 unknown row | unknown | 1 |
| `tray_format_string.json` | `format` is `"1"` (string) | 1 unknown row | unknown | 1 |
| `tray_built_no_offset.json` | `built` has no UTC offset | 1 unknown row | unknown | 1 |
| `tray_missing_attention_key.json` | `items` key is missing | 1 unknown row | unknown | 1 |
| `tray_non_array_attention.json` | `items` is an object, not an array | 1 unknown row | unknown | 1 |

`tray_bad_items.json`, read within 90 minutes of `built`, shows six rows:

| Element | Light | Counted |
| --- | --- | --- |
| a bare string | unknown (malformed item) | yes |
| `warn` with no `text` | unknown (malformed item) | yes |
| severity `3`, not a string | unknown (malformed item) | yes |
| `Bad` | unknown (case-sensitive match) | yes |
| `info` | none | no |
| `finding` | finding | yes |

That is five counted items, and the tray light is unknown (rank 2 beats finding's 3).
