// The page's browser seams: the relay's event stream, the once-per-key
// fetches of a track's lyrics and artist record, the uncached fetch of the
// idle wall's recent albums, and the screen Wake Lock.
// Coverage excludes this file, whose seams are the browser's: test_stream.mjs
// drives it with fakes, and a browser served by a relay exercises the rest.

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./lyrics.js").LyricsDoc} LyricsDoc */
/** @typedef {import("./panes.js").ArtistInfo} ArtistInfo */

/** The server-sent event type the relay pushes each view as. */
export const NOW_EVENT = "now";

/** The event each stream opens with: the build id of the relay's page files. */
export const BUILD_EVENT = "build";

/**
 * The waits before each reconnect once the browser has given up, in order;
 * the last repeats. EventSource retries a dropped stream itself, but not one
 * the relay refused (a 503, a 403), which it closes for good.
 */
export const RECONNECT_SCHEDULE_MS = Object.freeze([5000, 10000, 30000, 60000]);

/**
 * Listen on `source` for `type` events, handing each one's parsed data to
 * `handle`; an event whose data is not JSON is skipped with a warning.
 * @param {EventSource} source
 * @param {string} type
 * @param {(data: any) => void} handle
 */
function listenJson(source, type, handle) {
  source.addEventListener(type, (event) => {
    let data;
    try {
      data = JSON.parse(/** @type {MessageEvent<string>} */ (event).data);
    } catch {
      console.warn("listensmith live: an event that was not JSON was skipped");
      return;
    }
    handle(data);
  });
}

/**
 * Listen for `now` events on `url`, handing each parsed view to `onView`,
 * and, given `onBuild`, each `build` event's id to it (undefined when the
 * event names none). A dropped stream is EventSource's own retry; a closed
 * one is reopened on RECONNECT_SCHEDULE_MS, which a successful open starts
 * again from its first wait. The relay sends the build id and the current
 * view on every connect, so nothing is replayed here.
 * @param {string} url
 * @param {(view: View) => void} onView
 * @param {(id: unknown) => void} [onBuild]
 */
export function connect(url, onView, onBuild) {
  let attempt = 0;
  const open = () => {
    const source = new EventSource(url);
    source.addEventListener("open", () => {
      attempt = 0;
    });
    if (onBuild) {
      listenJson(source, BUILD_EVENT, (data) => onBuild(data?.id));
    }
    listenJson(source, NOW_EVENT, onView);
    source.addEventListener("error", () => {
      if (source.readyState !== EventSource.CLOSED) {
        return; // the browser is retrying on its own
      }
      const last = RECONNECT_SCHEDULE_MS.length - 1;
      const wait = RECONNECT_SCHEDULE_MS[Math.min(attempt, last)];
      attempt += 1;
      setTimeout(open, wait);
    });
  };
  open();
}

/**
 * Records held at most: twice the relay's key table of 64 tracks, which
 * spans every key for its two common routes (lyrics, artist). A key with
 * album or song notes too holds up to four, so fewer keys fit; an evicted
 * record is only fetched again. The relay's test_rl_tracks pins this value.
 */
export const CACHE_CAP = 64 * 2;

/** Fetched records by path, oldest first. @type {Map<string, Promise<unknown>>} */
const cache = new Map();

/**
 * GET `path` as JSON, once: a success is cached (a key names one track) until
 * CACHE_CAP newer paths push it out, oldest first; a failure is not cached,
 * so a later event asks again.
 * @param {string} path
 * @param {boolean} [refresh]  ask again even when held, keeping the new answer
 * @returns {Promise<unknown>}  undefined when the route did not answer
 */
function getOnce(path, refresh = false) {
  if (refresh) {
    // Re-inserted below as the newest, so the cap evicts it last.
    cache.delete(path);
  }
  const held = cache.get(path);
  if (held) {
    return held;
  }
  const pending = fetch(path, { headers: { Accept: "application/json" } })
    .then((response) => (response.ok ? response.json() : undefined))
    .catch(() => undefined) // offline or refused: the page draws without it
    .then((body) => {
      // Only this fetch's own entry: an evicted path may be pending again.
      if (body === undefined && cache.get(path) === pending) {
        cache.delete(path);
      }
      return body;
    });
  cache.set(path, pending);
  if (cache.size > CACHE_CAP) {
    cache.delete(/** @type {string} */ (cache.keys().next().value));
  }
  return pending;
}

/**
 * GET `path` as JSON, every time and past the browser's HTTP cache, for an
 * answer that changes as music plays (`/recent`); nothing is kept here.
 * @param {string} path
 * @returns {Promise<unknown>}  undefined when the route did not answer
 */
export function getFresh(path) {
  return fetch(path, {
    headers: { Accept: "application/json" },
    cache: "no-store",
  })
    .then((response) => (response.ok ? response.json() : undefined))
    .catch(() => undefined); // offline or refused: the page draws without it
}

/**
 * The lyrics, artist record, album notes, and song notes for `key`, each
 * fetched only when the view says its route will answer, and each at most
 * once per key, except that `retimed` asks for the lyrics again: the relay
 * serves new stamps for the key once its lyrics offset changes (steps.js
 * `lyricsRetimed`). The relay answers every JSON route `no-store`, so the
 * browser's cache holds none. The album and song answers come back as
 * fetched; steps.js checks them as it merges them.
 * @param {string} key
 * @param {{lyrics: boolean, artist: boolean, album?: boolean, song?: boolean}} wants
 * @param {boolean} [retimed]
 * @returns {Promise<{lyrics?: LyricsDoc, artist?: ArtistInfo, album?: unknown, song?: unknown}>}
 */
export async function fetchOnce(key, wants, retimed = false) {
  const name = encodeURIComponent(key);
  const [lyrics, artist, album, song] = await Promise.all([
    wants.lyrics ? getOnce(`/lyrics/${name}`, retimed) : undefined,
    wants.artist ? getOnce(`/artist/${name}`) : undefined,
    wants.album ? getOnce(`/album/${name}`) : undefined,
    wants.song ? getOnce(`/song/${name}`) : undefined,
  ]);
  return {
    lyrics: /** @type {LyricsDoc | undefined} */ (lyrics),
    artist: /** @type {ArtistInfo | undefined} */ (artist),
    album,
    song,
  };
}

/**
 * The screen Wake Lock, held while the page wants it, where the browser
 * offers one (the Mac's own localhost or 127.0.0.1; a plain-HTTP tablet page
 * has none, and live.md gives its steps). The browser drops the lock when
 * the page is hidden, so it is asked for again on becoming visible, but only
 * while still wanted; awake.js decides when that is.
 * @returns {(wanted: boolean) => void}  tell it whether the lock is wanted now
 */
export function keepAwake() {
  if (!("wakeLock" in navigator)) {
    return () => {};
  }
  let wanted = false;
  let asking = false;
  /** @type {WakeLockSentinel | null} */
  let held = null;
  const drop = () => {
    const sentinel = held;
    held = null;
    // A release can reject (the lock already lost, the document gone); the
    // lock is dropped either way, so the failure is logged, not left to
    // surface as an unhandled rejection.
    sentinel?.release().catch((/** @type {Error} */ error) => {
      console.info(
        `listensmith live: wake lock release failed (${error.name})`,
      );
    });
  };
  const granted = (/** @type {WakeLockSentinel} */ sentinel) => {
    asking = false;
    held = sentinel;
    sentinel.addEventListener("release", () => {
      if (held === sentinel) {
        held = null; // dropped by the browser: ask again when visible
      }
    });
    if (!wanted) {
      drop(); // the want ended while the request was pending
    }
  };
  const ask = () => {
    if (!wanted || held || asking || document.visibilityState !== "visible") {
      return;
    }
    asking = true;
    navigator.wakeLock.request("screen").then(granted, (error) => {
      asking = false;
      // Refused (battery saver, a policy): the page works without it.
      console.info(`listensmith live: no wake lock (${error.name})`);
    });
  };
  document.addEventListener("visibilitychange", ask);
  return (next) => {
    wanted = next;
    if (wanted) {
      ask();
    } else {
      drop();
    }
  };
}
