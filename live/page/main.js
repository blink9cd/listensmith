// The page's wiring: each `now` event passes through the idle grace, its
// records are fetched once per key, and the page is drawn; an animation-frame
// loop then redraws only while the shown view is playing, so a paused, stale,
// or idle page holds still. Going idle fetches the recent albums for the
// cover wall, whose drift is the stylesheet's; one interval timer redraws
// the wall while idle (its swaps, its caption's age; idle_wall.js decides
// whether and how often it runs, and when to fetch the albums again). The
// Wake Lock follows the shown state, and a stream that brings a new build id
// reloads the page, while one that brings the same id refreshes the wall
// (build.js). Every
// decision lives in a tested module; this file holds only the browser's
// clock, timers, and frame loop. Coverage excludes it; only a browser
// exercises it.
import { wakeMode, wantsWakeLock } from "./awake.js";
import { buildWatcher } from "./build.js";
import { frameLoop } from "./frame_loop.js";
import { expireGrace, initialShown, receiveView } from "./idle_grace.js";
import { livePosition } from "./position.js";
import { draw } from "./render.js";
import { fallbackStep } from "./steps.js";
import { connect, fetchOnce, getFresh, keepAwake } from "./stream.js";
import { idleWall } from "./idle_wall.js";

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./idle_grace.js").Shown} Shown */
/** @typedef {import("./lyrics_pane.js").PageHost} PageHost */

const EVENTS_URL = "/events";
const RECENT_URL = "/recent";

/**
 * The idle wall's keeper (idle_wall.js), given the browser's seams.
 * @param {() => void} redraw
 */
function browserWall(redraw) {
  return idleWall(redraw, {
    fetchRecent: () => getFresh(RECENT_URL),
    now: () => performance.now(),
    every: (ms, run) => {
      const timer = setInterval(run, ms);
      return () => clearInterval(timer);
    },
    after: (ms, run) => {
      const timer = setTimeout(run, ms);
      return () => clearTimeout(timer);
    },
    screen: () => ({ width: window.innerWidth, height: window.innerHeight }),
  });
}

/**
 * Start the page in `root`: hide the file:// note, connect, keep awake.
 * @param {HTMLElement} root
 * @param {HTMLElement} note
 */
function start(root, note) {
  note.hidden = true;
  /** @type {Shown} */
  let shown = initialShown(performance.now());
  /** @type {{lyrics?: import("./lyrics.js").LyricsDoc, artist?: import("./panes.js").ArtistInfo}} */
  let records = {};
  let graceTimer = 0;
  const mode = wakeMode(location.search);
  const setAwake = keepAwake();
  const wall = browserWall(() => render());

  const render = () => {
    const { view } = shown;
    const duration = view.track?.duration_seconds;
    const now = performance.now();
    const positionSeconds = livePosition(view, shown.arrivedMs, now, duration);
    const step = fallbackStep(view);
    draw(root, step, view.state, {
      view,
      positionSeconds,
      host,
      ...records,
      // Only while idle: a playing frame never measures the screen.
      wall: step === "idle" ? wall.data(now) : undefined,
    });
  };

  /** @type {PageHost} */
  const host = {
    now: () => performance.now(),
    after: (ms, run) => {
      const timer = setTimeout(run, ms);
      return () => clearTimeout(timer);
    },
    redraw: render,
  };

  const { restart } = frameLoop(render, () => shown.view.state === "playing", {
    request: (run) => requestAnimationFrame(run),
    cancel: (id) => cancelAnimationFrame(id),
  });

  /** @param {Shown} next */
  const show = (next) => {
    if (next.view.key !== shown.view.key) {
      records = {};
    }
    shown = next;
    setAwake(wantsWakeLock(mode, shown.view.state));
    wall.sync(fallbackStep(shown.view) === "idle");
    clearTimeout(graceTimer);
    if (shown.graceUntilMs !== null) {
      // On expiry expireGrace decides; a timer that fires a moment early
      // leaves the grace pending, and this arms it again.
      const wait = Math.max(shown.graceUntilMs - performance.now(), 0);
      graceTimer = setTimeout(
        () => show(expireGrace(shown, performance.now())),
        wait,
      );
    }
    // Last, so a draw that throws cannot skip arming the grace timer.
    restart();
  };

  /** @param {string} key */
  const fetchRecords = (key) => {
    const { view } = shown;
    const wants = {
      lyrics: view.lyrics !== "none",
      artist: !!view.artist_panel,
    };
    fetchOnce(key, wants).then((fetched) => {
      if (shown.view.key === key) {
        // Merged, so an earlier fetch for the key finishing late never
        // drops a record a later one already brought.
        records = {
          lyrics: fetched.lyrics ?? records.lyrics,
          artist: fetched.artist ?? records.artist,
        };
        restart();
      }
    });
  };

  connect(
    EVENTS_URL,
    (incoming) => {
      show(receiveView(shown, incoming, performance.now()));
      if (shown.view === incoming && incoming.key) {
        fetchRecords(incoming.key);
      }
    },
    // A reconnect with the same build id may follow a relay restart, whose
    // new process serves none of the wall's old cover keys.
    buildWatcher(
      () => location.reload(),
      () => wall.reconnected(),
    ),
  );
  setAwake(wantsWakeLock(mode, shown.view.state));
  wall.sync(fallbackStep(shown.view) === "idle");
  // A turned or resized screen takes a new grid; any other step redraws as is.
  window.addEventListener("resize", render);
}

const root = document.getElementById("live");
const note = document.getElementById("served-note");
// From a file the module never loads; this guards a browser that loads it anyway.
if (root && note && location.protocol !== "file:") {
  start(root, note);
}
