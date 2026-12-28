// The view a `now` event carries, and which fallback step it draws.
//
// The relay sends `position_seconds` already advanced to its send time, so
// the page never compares its clock with the Mac's (position.js counts on from
// there).
import { parseAlbum } from "./album.js";
import { parseSong } from "./song.js";

/**
 * @typedef {object} Track
 * @property {string} artist
 * @property {string} title
 * @property {string} [album]
 * @property {number} [duration_seconds]
 * @property {string} [media_type]
 * @property {number} [year]  the release year; absent when unknown
 * @property {boolean} [favorited]  true draws a heart; absent when unknown
 */

/**
 * One `now` event's data. An `idle` view carries the state alone.
 * @typedef {object} View
 * @property {string} state  "playing", "paused", "stale", or "idle"
 * @property {number} [position_seconds]
 * @property {number} [rate]
 * @property {Track} [track]
 * @property {string} [key]  opaque, names the track's /lyrics, /art, and /artist routes
 * @property {"timed" | "untimed" | "none"} [lyrics]
 * @property {boolean} [art]  whether /art/<key> will answer
 * @property {boolean} [artist_panel]  whether the artist step applies: a
 *   panel-worthy artist record and no lyrics
 * @property {boolean} [artist]  whether /artist/<key> will answer, lyrics or
 *   not; missing (an older relay) falls back to artist_panel
 * @property {boolean} [album]  whether /album/<key> will answer: linernotes
 *   holds album notes; sent only when true, so missing reads as false
 * @property {boolean} [song]  whether /song/<key> will answer: linernotes
 *   holds song notes; sent only when true, so missing reads as false
 * @property {boolean} [ended]  whether the track has ended, as the relay
 *   decides it from the player; missing (an older relay) reads as false
 * @property {number} [lyrics_offset_ms]  the track's saved lyrics nudge in
 *   integer ms, for display only: the relay has already shifted the stamps
 *   /lyrics/<key> serves; missing (an older relay) reads as 0
 * @property {number} [lyrics_rev]  monotonic revision bumped when supplement
 *   lyrics are added or replaced for the same key; missing reads as 0
 */

/** @typedef {"timed" | "untimed" | "artist" | "art" | "idle"} Step */

/**
 * The step a view falls to: timed lyrics, else untimed lyrics, else the art
 * beside the artist panel, else large art. No track is the idle screen.
 * @param {View} view
 * @returns {Step}
 */
export function fallbackStep(view) {
  if (view.state === "idle" || !view.track) {
    return "idle";
  }
  if (view.lyrics === "timed" || view.lyrics === "untimed") {
    return view.lyrics;
  }
  return view.artist_panel ? "artist" : "art";
}

/**
 * Which records the page fetches for a view: the lyrics when it has any, and
 * the artist record when the relay's `artist` flag says one exists, so a
 * tile may show it beside the lyrics. An older relay sends no `artist`, and
 * there `artist_panel` is the only word on the record. The album and song
 * notes are asked for when their flags are true.
 * @param {View} view
 * @returns {Wants}
 */
export function recordsWanted(view) {
  return {
    lyrics: view.lyrics === "timed" || view.lyrics === "untimed",
    artist:
      typeof view.artist === "boolean" ? view.artist : !!view.artist_panel,
    album: view.album === true,
    song: view.song === true,
  };
}

/**
 * Which of a key's records to fetch.
 * @typedef {{lyrics: boolean, artist: boolean, album: boolean, song: boolean}} Wants
 */

/**
 * Which of a key's records a fetch that asked for them has settled, found
 * or not; reset with the records on each key change.
 * @typedef {{lyrics?: boolean, artist?: boolean, album?: boolean, song?: boolean}} Settled
 */

/**
 * Where a record stands: `held` (fetched and kept), `loading` (the frame
 * flags it and no fetch asking for it has settled for this key), or `none`
 * (unflagged, or a fetch asking for it brought nothing: a 404, a refusal,
 * a network error, a malformed answer).
 * @typedef {"held" | "loading" | "none"} RecordState
 */

/**
 * `settled` with every record `wants` asked for marked settled, for a fetch
 * that has resolved. A fresh object; `settled` is not changed.
 * @param {Settled} settled
 * @param {Wants} wants
 * @returns {Required<Settled>}
 */
export function settledWith(settled, wants) {
  return {
    lyrics: !!settled.lyrics || wants.lyrics,
    artist: !!settled.artist || wants.artist,
    album: !!settled.album || wants.album,
    song: !!settled.song || wants.song,
  };
}

/**
 * Each record's state for `view`: held when `records` has it, else loading
 * while the frame flags it (recordsWanted) and `settled` does not, else none.
 * @param {View} view
 * @param {Records} records
 * @param {Settled} settled
 * @returns {Record<keyof Wants, RecordState>}
 */
export function recordStates(view, records, settled) {
  const wants = recordsWanted(view);
  const stateOf = (/** @type {keyof Wants} */ name) => {
    if (records[name]) {
      return "held";
    }
    return wants[name] && !settled[name] ? "loading" : "none";
  };
  return {
    lyrics: stateOf("lyrics"),
    artist: stateOf("artist"),
    album: stateOf("album"),
    song: stateOf("song"),
  };
}

/**
 * Whether `after` retimes or replaces the lyrics `before` showed: the same key
 * with a different `lyrics_offset_ms` or `lyrics_rev`, so /lyrics/<key> now
 * serves updated stamps and the page must fetch them again. The page never
 * shifts a stamp itself.
 * @param {View} before
 * @param {View} after
 * @returns {boolean}
 */
export function lyricsRetimed(before, after) {
  return (
    !!after.key &&
    before.key === after.key &&
    ((before.lyrics_offset_ms ?? 0) !== (after.lyrics_offset_ms ?? 0) ||
      (before.lyrics_rev ?? 0) !== (after.lyrics_rev ?? 0))
  );
}

/** @typedef {{lyrics?: unknown, artist?: unknown, album?: unknown, song?: unknown}} Records */

/**
 * Keeps only the newest lyrics request's answer. A retime asks for the
 * key's lyrics again while an earlier request may still be pending, and the
 * two can land in either order; adopting whichever lands last could show the
 * older offset's stamps until the next frame. `ask` numbers each request
 * (only a request wanting lyrics outdates the ones before it), and `merge`
 * takes an answer's lyrics only from the newest request, its artist record
 * from any, so a late answer never drops a record a later one brought. The
 * album and song notes, too, come from any answer for the key (they do not
 * change with an offset), checked here so only a well-formed record is held.
 * @returns {{
 *   ask: (wants: {lyrics: boolean}) => number,
 *   merge: (held: Records, fetched: Records, ticket: number) => Records,
 *   settle: (settled: Settled, wants: Wants, ticket: number) => Required<Settled>,
 * }}
 */
export function recordsKeeper() {
  let newest = 0;
  const album = parsedOnce(parseAlbum);
  const song = parsedOnce(parseSong);
  return {
    ask: (wants) => {
      if (wants.lyrics) {
        newest += 1;
      }
      return newest;
    },
    merge: (held, fetched, ticket) => ({
      lyrics: ticket === newest ? (fetched.lyrics ?? held.lyrics) : held.lyrics,
      artist: fetched.artist ?? held.artist,
      album: album(fetched.album) ?? held.album,
      song: song(fetched.song) ?? held.song,
    }),
    settle: (settled, wants, ticket) =>
      settledWith(settled, {
        ...wants,
        lyrics: wants.lyrics && ticket === newest,
      }),
  };
}

/**
 * `parse`, answering the same record for the same fetched object. main.js
 * merges a key's fetched answers on every frame with a key (fetchOnce hands
 * back the same objects), and the tile views compare their records by
 * identity (tile_views.js), so a fresh parse each frame would rebuild them
 * on every heartbeat, pause and seek.
 * @template T
 * @param {(json: unknown) => T | null} parse
 * @returns {(json: unknown) => T | null}
 */
function parsedOnce(parse) {
  /** @type {WeakMap<object, T | null>} */
  const parsed = new WeakMap();
  return (json) => {
    // Only an object can key the memo; anything else parses to null anyway.
    if (typeof json !== "object" || json === null) {
      return parse(json);
    }
    if (!parsed.has(json)) {
      parsed.set(json, parse(json));
    }
    return /** @type {T | null} */ (parsed.get(json));
  };
}
