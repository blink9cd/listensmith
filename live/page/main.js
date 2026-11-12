// The page's wiring: each `now` event is timed on arrival, its records are
// fetched once per key, and the page is drawn; an animation-frame loop then
// redraws only while the view is playing, so a paused, stale, or idle page
// holds still. Coverage excludes this file; only a browser exercises it.
import { livePosition } from "./position.js";
import { draw } from "./render.js";
import { fallbackStep } from "./steps.js";
import { connect, fetchOnce, requestWakeLock } from "./stream.js";

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./render.js").DrawData} DrawData */

const EVENTS_URL = "/events";

/**
 * Start the page in `root`: hide the file:// note, connect, keep awake.
 * @param {HTMLElement} root
 * @param {HTMLElement} note
 */
function start(root, note) {
  note.hidden = true;
  /** @type {View} */
  let view = { state: "idle" };
  let arrivedMs = performance.now();
  /** @type {{lyrics?: import("./lyrics.js").LyricsDoc, artist?: import("./render.js").ArtistInfo}} */
  let records = {};
  let frame = 0;

  const render = () => {
    const duration = view.track?.duration_seconds;
    const positionSeconds = livePosition(
      view,
      arrivedMs,
      performance.now(),
      duration,
    );
    draw(root, fallbackStep(view), view.state, {
      view,
      positionSeconds,
      ...records,
    });
  };

  const tick = () => {
    render();
    frame = view.state === "playing" ? requestAnimationFrame(tick) : 0;
  };

  const restart = () => {
    cancelAnimationFrame(frame);
    tick();
  };

  connect(EVENTS_URL, (next) => {
    const sameKey = next.key === view.key;
    view = next;
    arrivedMs = performance.now();
    if (!sameKey) {
      records = {};
    }
    restart();
    if (view.key) {
      const key = view.key;
      const wants = {
        lyrics: view.lyrics !== "none",
        artist: !!view.artist_panel,
      };
      fetchOnce(key, wants).then((fetched) => {
        if (view.key === key) {
          // Merged, so an earlier fetch for the key finishing late never
          // drops a record a later one already brought.
          records = {
            lyrics: fetched.lyrics ?? records.lyrics,
            artist: fetched.artist ?? records.artist,
          };
          restart();
        }
      });
    }
  });
  requestWakeLock();
}

const root = document.getElementById("live");
const note = document.getElementById("served-note");
// From a file the module never loads; this guards a browser that loads it anyway.
if (root && note && location.protocol !== "file:") {
  start(root, note);
}
