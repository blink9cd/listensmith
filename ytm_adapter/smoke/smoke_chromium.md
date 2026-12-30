# Chromium Playwright Smoke Test

`smoke_chromium.py` runs an end-to-end verification of the unpacked ListenSmith YouTube Music MV3 extension inside full Chromium (`channel="chromium"` with `--load-extension`), using local loopback stub `store` and `relay` servers and a routed local HTML fixture (zero external network traffic).

## Prerequisites

Install Playwright and Chromium in the active Python environment:

```bash
python -m playwright install chromium
```

## Usage

```bash
python smoke/smoke_chromium.py
```

### Arguments

| Option        | Default                                            | Description                                                       |
| ------------- | -------------------------------------------------- | ----------------------------------------------------------------- |
| `--extension` | `../extension` (resolved from `smoke_chromium.py`) | Path to the unpacked MV3 extension directory                      |
| `--timeout`   | `30.0`                                             | Timeout in seconds for Playwright actions and stub server polling |

### Exit Codes

- `0`: smoke test passed and all captured `playing_now` and `single` records validated against the ListenSmith contract validator (`../contract/contract.py`).
- `1`: an extension behavior or contract validation assertion failed.
- `2`: missing prerequisites (Playwright/Chromium or extension directory) or invalid arguments.
