"""Emit sample JSON records from extension/src/records.js for contract checks.

Provides a small Python helper that invokes Node via `bounded_run.run_bounded`
so contract validation tests can verify the live JavaScript record builders
against the ListenSmith contract validator (`../contract/contract.py`).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path += [
    str(Path(__file__).resolve().parents[1] / name) for name in ("bounded_run",)
]

import bounded_run  # noqa: E402 - import follows the sys.path bootstrap above

_HERE = Path(__file__).resolve().parent
RECORDS_MODULE = _HERE / "extension" / "src" / "records.js"
_NODE_TIMEOUT_S = 30.0

_EMIT_SCRIPT = """
const { buildSingle, buildPlayingNow } = await import(process.argv[1]);
const meta = { version: "0.1.0", mediaPlayer: "Chrome" };
const metaWithDevice = {
  ...meta,
  device: "Work Laptop",
  deviceType: "laptop",
};
const playWithVideo = {
  ls_play_id: "11111111-2222-4333-8444-555555555555",
  ls_piece: 1,
  title: "Harbor Lights",
  artist: "The Paper Lanterns",
  album: "Noon Tides",
  videoId: "VidSample01",
  artworkUrl: "https://lh3.googleusercontent.com/cover=w544-h544-l90-rj",
  duration: 413.4,
  startedAt: 1700000000.5,
  heardSeconds: 205.2,
  lastPosition: 205.2,
  lastReadAt: 1700000205.2,
  pausedAt: null,
  playbackRate: 1.0,
};
const playWithoutVideo = {
  ...playWithVideo,
  videoId: null,
  album: null,
  artworkUrl: null,
  duration: null,
};
const out = {
  single_with_video: buildSingle(playWithVideo, meta),
  single_without_video: buildSingle(playWithoutVideo, meta),
  single_with_device: buildSingle(playWithVideo, metaWithDevice),
  playing_now_with_video: buildPlayingNow(
    {
      kind: "playing_now",
      play: playWithVideo,
      state: "playing",
      position: 42.5,
      measuredAt: 1700000042.5,
    },
    meta,
  ),
  playing_now_without_video: buildPlayingNow(
    {
      kind: "playing_now",
      play: playWithoutVideo,
      state: "paused",
      position: 0,
      measuredAt: 1700000050,
    },
    meta,
  ),
  playing_now_with_device: buildPlayingNow(
    {
      kind: "playing_now",
      play: playWithVideo,
      state: "playing",
      position: 42.5,
      measuredAt: 1700000042.5,
    },
    metaWithDevice,
  ),
};
process.stdout.write(JSON.stringify(out));
"""


def emit_sample_records(records_module: Path = RECORDS_MODULE) -> dict[str, object]:
    """Invoke Node to build sample records from `records_module`."""
    completed = bounded_run.run_bounded(
        ["node", "--input-type=module", "-e", _EMIT_SCRIPT, records_module.as_uri()],
        timeout=_NODE_TIMEOUT_S,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"node exited with {completed.returncode}: {completed.stderr.strip()}"
        )
    loaded: object = json.loads(completed.stdout)
    if not isinstance(loaded, dict):
        raise ValueError("records emitter did not return a JSON object")
    return loaded
