// The page's wiring: each `now` event passes through the idle grace, its
// records are fetched once per key, and the page is drawn; an animation-frame
// loop then redraws only while the shown view is playing, so a paused, stale,
// or idle page holds still. Going idle fetches the recent albums for the
// cover wall, whose drift is the stylesheet's; one interval timer redraws
// the wall while idle (its swaps, its caption's age; idle_wall.js decides
// whether and how often it runs, and when to fetch the albums again). The
// Wake Lock follows the shown state, and a stream that brings a new build id
// reloads the page, while one that brings the same id refreshes the wall
// (build.js). The setup (the views in each cell) is the device's own:
// `?cells=`, else the browser's kept one, else Cover and Lyrics, chosen and
// changed by the picker (picker.js), which keeps the address carrying it. A
// tap shows the picker's button; a release in the lyrics pane counts only when it never
// dragged (lyrics_pane.js). The records fetched follow the relay's `artist`
// flag (steps.js), and a new `lyrics_offset_ms` for the same key fetches the
// lyrics again (steps.js `lyricsRetimed`). After each draw, the tiles drawn
// decide what else is fetched (answer_keepers.js): the recent albums while
// idle or beside a Recent wall tile, Status every 30 seconds while shown,
// and Track facts on each key change while shown, then every 30 seconds
// while it has no counted play or no good answer; album and song notes
// come with the records, when the view's flags say they exist, and a cell
// waiting on a flagged record stays empty until its fetch settles. Every
// decision lives in a tested module; this file holds only the browser's
// clock, timers, and frame loop. Coverage excludes it; only a browser
// exercises it.
import {
  STATUS_POLL_MS,
  keyedKeeper,
  pollKeeper,
  wantedAnswers,
} from "./answer_keepers.js";
import { createArtTheme } from "./art_theme.js";
import { wakeMode, wantsWakeLock } from "./awake.js";
import { attachControls, syncControls } from "./controls.js";
import { FACTS_ASK_AGAIN_MS, awaitsCountedPlay, parseFacts } from "./facts.js";
import { parseStatus } from "./status.js";
import { buildWatcher } from "./build.js";
import { frameLoop } from "./frame_loop.js";
import { expireGrace, initialShown, receiveView } from "./idle_grace.js";
import { filterNowView } from "./media_filter.js";
import { listenTaps, startPicker } from "./picker.js";
import { livePosition } from "./position.js";
import { draw } from "./render.js";
import { browserStorage } from "./setup_store.js";
import {
  fallbackStep,
  lyricsRetimed,
  recordsKeeper,
  recordsWanted,
} from "./steps.js";
import { connect, fetchOnce, getFresh, keepAwake } from "./stream.js";
import { idleWall } from "./idle_wall.js";

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./idle_grace.js").Shown} Shown */
/** @typedef {import("./lyrics_pane.js").PageHost} PageHost */

const EVENTS_URL = "/events";
const RECENT_URL = "/recent";
const STATUS_URL = "/status";
const FACTS_URL = "/track-facts/";
const ART_SAMPLE_SIZE = 24;

/**
 * Load a same-origin artwork URL into a small offscreen canvas and return its
 * RGBA pixels, or `null` when loading, context creation, or readback fails.
 * @param {string} url
 * @param {(pixels: Uint8ClampedArray | null) => void} onDone
 */
function sampleArtPixels(url, onDone) {
  const img = new Image();
  img.addEventListener("load", () => {
    try {
      const canvas = document.createElement("canvas");
      canvas.width = ART_SAMPLE_SIZE;
      canvas.height = ART_SAMPLE_SIZE;
      const ctx = canvas.getContext("2d");
      if (!ctx) {
        onDone(null);
        return;
      }
      ctx.drawImage(img, 0, 0, ART_SAMPLE_SIZE, ART_SAMPLE_SIZE);
      onDone(ctx.getImageData(0, 0, ART_SAMPLE_SIZE, ART_SAMPLE_SIZE).data);
    } catch {
      onDone(null);
    }
  });
  img.addEventListener("error", () => onDone(null));
  img.src = url;
}

/**
 * The browser's interval, as the keepers take it: run every `ms`.
 * @param {number} ms
 * @param {() => void} run
 * @returns {() => void}  its cancel
 */
function browserEvery(ms, run) {
  const timer = setInterval(run, ms);
  return () => clearInterval(timer);
}

/**
 * The idle wall's keeper (idle_wall.js), given the browser's seams.
 * @param {() => void} redraw
 */
function browserWall(redraw) {
  return idleWall(redraw, {
    fetchRecent: () => getFresh(RECENT_URL),
    now: () => performance.now(),
    every: browserEvery,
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
  /** @type {View} */
  let lastRawView = shown.view;
  let lastRawArrivedMs = shown.arrivedMs;
  /**
   * @type {{
   *   lyrics?: import("./lyrics.js").LyricsDoc,
   *   artist?: import("./panes.js").ArtistInfo,
   *   album?: import("./album.js").AlbumInfo,
   *   song?: import("./song.js").SongInfo,
   * }}
   */
  let records = {};
  // Which records a fetch for the shown key has settled (steps.js
  // `recordStates`): a flagged record not yet held waits, empty, until then.
  /** @type {import("./steps.js").Settled} */
  let settled = {};
  const keeper = recordsKeeper();
  let graceTimer = 0;
  const mode = wakeMode(location.search);
  const setAwake = keepAwake();
  const wall = browserWall(() => render());
  const artTheme = createArtTheme(document.documentElement, sampleArtPixels);

  const status = pollKeeper(
    () => render(),
    { fetch: () => getFresh(STATUS_URL), every: browserEvery },
    parseStatus,
    STATUS_POLL_MS,
  );
  const facts = keyedKeeper(
    () => render(),
    {
      fetch: (key) => getFresh(`${FACTS_URL}${encodeURIComponent(key)}`),
      every: browserEvery,
    },
    parseFacts,
    awaitsCountedPlay,
    FACTS_ASK_AGAIN_MS,
  );
  // What the last draw's tiles wanted fetched (answer_keepers.js).
  let wanted = wantedAnswers("idle", []);

  const render = () => {
    const { view } = shown;
    const duration = view.track?.duration_seconds;
    const now = performance.now();
    const positionSeconds = livePosition(view, shown.arrivedMs, now, duration);
    const step = fallbackStep(view);
    const display = picker.display();
    const tiles = draw(root, step, view.state, {
      view,
      positionSeconds,
      host,
      cells: picker.cells(),
      display,
      ...records,
      settled,
      facts: facts.current(view.key),
      factsFailed: facts.failed(view.key),
      status: status.current(),
      recent: wall.answer(now, display.mediaFilter),
      epochMs: Date.now(),
      // Only while idle: a playing frame never measures the screen.
      wall: step === "idle" ? wall.data(now, display.mediaFilter) : undefined,
    });
    artTheme.sync(
      step === "idle" ? "" : (view.key ?? ""),
      step !== "idle" && !!view.art,
      display.adaptiveColor,
    );
    // Each keeper fetches only while a drawn tile (or idle) wants it.
    wanted = wantedAnswers(step, tiles);
    syncControls(root, view.state === "playing");
    wall.sync(wanted.recent);
    status.sync(wanted.status);
    facts.sync(wanted.facts && view.key ? view.key : null);
  };

  /** @type {PageHost} */
  const host = {
    now: () => performance.now(),
    after: (ms, run) => {
      const timer = setTimeout(run, ms);
      return () => clearTimeout(timer);
    },
    redraw: render,
    tap: () => picker.tap(),
  };

  const picker = startPicker(document, {
    parent: document.body,
    host,
    storage: browserStorage(window),
    search: () => location.search,
    // The address carries the setup, so a bookmark or a link reopens it.
    replaceSearch: (search) =>
      history.replaceState(
        history.state,
        "",
        `${location.pathname}${search}${location.hash}`,
      ),
    redraw: () => {
      const nextFilter = picker.display().mediaFilter;
      if (nextFilter !== lastFilter) {
        lastFilter = nextFilter;
        const filtered = filterNowView(lastRawView, nextFilter);
        const now = performance.now();
        const nextShown =
          filtered.state === "idle"
            ? { view: filtered, arrivedMs: now, graceUntilMs: null }
            : {
                view: filtered,
                arrivedMs: lastRawArrivedMs,
                graceUntilMs: null,
              };
        show(nextShown);
        if (shown.view.key) {
          fetchRecords(shown.view.key, false);
        }
        return;
      }
      render();
    },
    address: () => location.href,
    // Absent outside a secure context (plain http to another device): the
    // throw is caught, and Copy link shows the address instead.
    copy: (text) => navigator.clipboard.writeText(text),
  });
  let lastFilter = picker.display().mediaFilter;
  listenTaps(root, () => picker.tap());
  attachControls(root, () => shown.view);

  const { restart } = frameLoop(render, () => shown.view.state === "playing", {
    request: (run) => requestAnimationFrame(run),
    cancel: (id) => cancelAnimationFrame(id),
  });

  /**
   * @param {Shown} next
   * @param {boolean} [clearLyrics]
   */
  const show = (next, clearLyrics = false) => {
    if (next.view.key !== shown.view.key) {
      records = {};
      settled = {};
      // A Recent wall tile shown beside a new track: the last one may now
      // be among the recent albums. The wall syncs itself after each draw.
      if (wanted.recent && next.view.key) {
        wall.refresh();
      }
    } else if (clearLyrics || next.view.lyrics === "none") {
      records = { ...records, lyrics: undefined };
      settled = { ...settled, lyrics: false };
    }
    shown = next;
    setAwake(wantsWakeLock(mode, shown.view.state));
    picker.setIdle(fallbackStep(shown.view) === "idle");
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

  /**
   * @param {string} key
   * @param {boolean} retimed  the lyrics offset changed: fetch them again
   */
  const fetchRecords = (key, retimed) => {
    const wants = recordsWanted(shown.view);
    const ticket = keeper.ask(wants);
    fetchOnce(key, wants, retimed).then((fetched) => {
      if (shown.view.key === key) {
        // Only the newest request's lyrics are adopted (steps.js
        // `recordsKeeper`), so a retime's older answer landing late never
        // brings back the stamps it replaced.
        records = /** @type {typeof records} */ (
          keeper.merge(records, fetched, ticket)
        );
        settled = keeper.settle(settled, wants, ticket);
        restart();
      }
    });
  };

  connect(
    EVENTS_URL,
    (incoming) => {
      lastRawView = incoming;
      lastRawArrivedMs = performance.now();
      const effective = filterNowView(incoming, picker.display().mediaFilter);
      // Judged against the view shown before this one replaces it.
      const retimed = lyricsRetimed(shown.view, effective);
      show(receiveView(shown, effective, lastRawArrivedMs), retimed);
      if (shown.view === effective && effective.key) {
        // Retimed, the new lyrics redraw at the position the view gives.
        fetchRecords(effective.key, retimed);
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
  // A turned or resized screen takes a new wall grid; the tiles follow the
  // orientation in CSS alone, so any other step redraws as is.
  window.addEventListener("resize", () => render());
}

const root = document.getElementById("live");
const note = document.getElementById("served-note");
// From a file the module never loads; this guards a browser that loads it anyway.
if (root && note && location.protocol !== "file:") {
  start(root, note);
}
