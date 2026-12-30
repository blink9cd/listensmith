# ListenSmith YouTube Music Adapter

Chromium Manifest V3 extension that observes playback in `https://music.youtube.com/*` tabs, sends live `playing_now` updates to a local ListenSmith relay, and submits completed `single` listens to a local ListenSmith store.

## Architecture

- `extension/content.js`: classic content script injected on `https://music.youtube.com/*`. Attaches to the dynamically mounted `<video>` element, polls every 2 seconds while playing, detects `.ad-showing` on the player, reads `navigator.mediaSession.metadata` and watch links, and forwards raw snapshots to the service worker.
- `extension/worker.js`: ES module MV3 service worker. Serializes all state-mutating work through an async mutex chain, runs the pure playback state machine (`extension/src/engine.js`), posts coalesced `playing_now` payloads to `relay`, and queues/drains `single` listens to `store` via `chrome.storage.local` and a 1-minute `chrome.alarms` drain timer.
- `extension/src/`: pure, build-free ES modules (`config.js`, `snapshot.js`, `engine.js`, `records.js`, `queue.js`, `transport.js`) with 100% branch, line, and function coverage.
- `extension/popup.{html,js,css}`: toolbar popup with an Enabled toggle, passive `store` and `relay` status badges, current track display, pending/refused queue counts, and a button to open Options.
- `extension/options.{html,js,css}`: configuration page for the 64-character hex token, loopback `store` and `relay` ports, optional **Device label** (`ls_device`, up to 64 characters) and **Device type** (`ls_device_type`: `desktop`, `laptop`, `phone`, `tablet`, or `other`), inline validation, and an independent **Test connection** probe.

## Installation (Load Unpacked)

1. Open `chrome://extensions` in Chrome or Chromium.
2. Enable **Developer mode** in the top-right corner.
3. Click **Load unpacked** and select this folder's `extension/` directory.
4. Pin **ListenSmith YouTube Music Adapter** to the toolbar if you want quick access to the popup.

## One-Time Token Setup

On a fresh install the token is empty and playback reporting stays idle (nothing is queued).

1. Click the extension icon and select **Options** (or open **Extension options** from `chrome://extensions`).
2. Paste your 64-character lowercase hexadecimal ListenSmith token into **ListenSmith Token**.
3. Confirm the loopback ports match your local ListenSmith services (defaults: Store `47831`, Relay `47832`).
4. Optionally set **Device label** (up to 64 characters, trimmed) and **Device type** (`desktop`, `laptop`, `phone`, `tablet`, or `other`). Both are strictly opt-in and omitted from submitted records when left blank.
5. Click **Test connection** to probe `GET http://127.0.0.1:<storePort>/1/validate-token` and `GET http://127.0.0.1:<relayPort>/now` independently.
6. Click **Save**.

## Listen-Counting Semantics

The playback engine (`extension/src/engine.js`) mirrors ListenSmith's scrobbler rules:

- **Minimum heard threshold**: a closed play emits a `single` listen only when `heardSeconds > 2.0`.
- **Scrub tolerance and playback rate**: expected position advance scales with the active `playbackRate` (`elapsed * playbackRate`); position jumps that diverge by more than `1.5` seconds earn zero credit and emit a fresh `playing_now` update. Non-1.0 playback speeds are reported via `ls_rate` on `playing_now` records, and changing speed emits an immediate `playing_now` update.
- **Repeat detection**: seeking back into the first `3.0` seconds after playing past `3.0` seconds closes the current play and opens a new play.
- **Pause and sleep split**: resuming after a pause or sleep gap of at least `1800` seconds (30 minutes) closes the previous piece and starts the next `ls_piece` under the same `ls_play_id` (rolling over to a fresh UUID after piece `999`). Resuming from an initial pause (or a snippet with `heardSeconds <= 2.0`) keeps `ls_piece` at `1` instead of skipping piece 1.
- **Heartbeats**: while playing continuously, `playing_now` heartbeats emit every `30` seconds.
- **Ads**: while `#movie_player` or `.html5-video-player` carries `.ad-showing`, ad playback is ignored and any actively playing track emits a `paused` `playing_now` update and pauses accumulation until content resumes.
- **Multi-tab behavior**: non-playing or ad snapshots from background tabs are ignored; a playing snapshot in another tab closes the previous play and takes over.
- **Disabling, clearing the token, and closing tabs**: disabling the extension, clearing the token, or closing the active tab closes any open play, queues a `single` listen if `heardSeconds > 2.0`, and immediately posts `stopped` to `relay`. Disabling also pauses queue draining until re-enabled.
- **Offline queue**: `single` listens are stored in `chrome.storage.local` (up to `500` pending and `50` refused entries). `400` and `413` responses move the entry to `refused`; transient errors retry with escalating backoff (`5s`, `15s`, `60s`, `300s`) and a 1-minute `chrome.alarms` drain cycle.

## MV3 Permissions

| Permission                    | Scope                               | Why it is required                                                                                                                                        |
| ----------------------------- | ----------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `storage`                     | Extension local and session storage | Persists configuration and the offline listen queue in `chrome.storage.local`, and active playback state plus passive status in `chrome.storage.session`. |
| `alarms`                      | Extension alarms                    | Schedules the 1-minute periodic drain of queued listens when the service worker wakes from idle.                                                          |
| `http://127.0.0.1/*`          | Host permission                     | Allows the service worker to send requests to local ListenSmith `store` and `relay` loopback servers only.                                                |
| `https://music.youtube.com/*` | Content script match                | Injects `content.js` on YouTube Music tabs to observe `<video>` events, `.ad-showing`, and `navigator.mediaSession.metadata`.                             |

## Verification and Testing

Run the local quality and unit test suites from this directory:

```bash
npm run check
npm test
```

Run the Python contract test that validates sample JSON records emitted by `extension/src/records.js` against the ListenSmith contract validator (`../contract/contract.py`):

```bash
python -m unittest test_ytm_adapter.py
```

### On-Demand Chromium Playwright Smoke Test

End-to-end verification in a real Chromium instance with the unpacked MV3 extension loaded is provided by `smoke/smoke_chromium.py`.

Prerequisites: Playwright and Chromium installed in the active Python environment (`python -m playwright install chromium`).

```bash
python smoke/smoke_chromium.py
```

Named options (`--extension`, `--timeout`) and exit codes are documented in `smoke/smoke_chromium.md` and `python smoke/smoke_chromium.py --help`. The smoke script launches full Chromium (`channel="chromium"`, `--load-extension`), starts local loopback stub `store` and `relay` servers, configures the extension through `extension/options.html` (including **Test connection**), drives a routed local YouTube Music fixture with `.ad-showing` toggling (zero external network), and validates every captured `playing_now` and `single` payload against the ListenSmith contract validator (`../contract/contract.py`).
