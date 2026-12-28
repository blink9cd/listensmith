// Draws one step of the live page into its root. DOM work only: no timers
// and no fetches of its own. main.js calls draw() on every event and, while
// playing, on every animation frame, so a frame must cost next to nothing:
// each view is rebuilt only when its own inputs change (the Cover view's art,
// timer, and caption each for their own, cover_view.js; the Lyrics view for
// its key, step, lyrics document, or footer; the Artist view for its key or
// record), a root class is touched only when it differs, and the lyrics pane
// does the least work a frame allows (lyrics_pane.js).
//
// The page is tiles (tiles.js): one per cell of the setup in `data.cells`,
// the default when absent, each view drawn into its tile. A cell whose view
// has nothing to show for the track (layouts.js) keeps its tile and draws its
// note instead; one whose record the frame flags and is still
// on its way (steps.js `recordStates`) keeps its tile empty, with no note
// until the fetch settles with none. The layout never changes on its own. A view
// whose tile moves, as when the picker reorders the cells, is moved into its
// new tile, never rebuilt, so the art never blinks and the lyrics keep a hand
// scroll. The end mark is the view's `ended` alone: a lyrics pane shows it;
// with none drawn, the caption shows it beside the artist.
//
// Idle takes the tiles down and draws the cover wall (wall_pane.js) over the
// whole root once idle_wall.js has fetched its answer, and nothing before;
// the wall is rebuilt only for a new answer, grid, or mode, and otherwise
// only the tile a swap changed is touched.
//
// Round two's views (Track facts, Album, Song, Artist and album, Status,
// Lyrics over cover, and Recent wall) are placed by tile_views.js, from the
// same resolved tiles; Lyrics over cover with no lyrics, or whose flagged
// lyrics a fetch brought none of, draws its cover alone, with no note.
//
// The root keeps its layout class (`layout-split`); draw() owns the
// `step-*` and `state-*` classes beside it, and tiles.js the `shape-*` one.
import { coverView, disposeCover, updateCover } from "./cover_view.js";
import { DEFAULT_CELLS, resolveTiles } from "./layouts.js";
import {
  dropLyricsPane,
  lyricsSlot,
  placeLyricsPane,
  seat,
} from "./lyrics_slot.js";
import { artistPanel, element, rebuilt } from "./panes.js";
import { DEFAULT_DISPLAY_PREFS } from "./setup_store.js";
import { recordStates } from "./steps.js";
import { dropExtraViews, extraViews, placeExtraViews } from "./tile_views.js";
import { clearTiles, placeNotes, placeTiles } from "./tiles.js";
import { updateWall, wallPane } from "./wall_pane.js";

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./steps.js").Track} Track */
/** @typedef {import("./steps.js").Step} Step */
/** @typedef {import("./lyrics.js").LyricsDoc} LyricsDoc */
/** @typedef {import("./panes.js").ArtistInfo} ArtistInfo */
/** @typedef {import("./panes.js").Built} Built */
/** @typedef {import("./cover_view.js").CoverView} CoverView */
/** @typedef {import("./lyrics_pane.js").PageHost} PageHost */
/** @typedef {import("./wall.js").RecentAnswer} RecentAnswer */
/** @typedef {import("./wall.js").WallGrid} WallGrid */
/** @typedef {import("./album.js").AlbumInfo} AlbumInfo */
/** @typedef {import("./song.js").SongInfo} SongInfo */
/** @typedef {import("./facts.js").Facts} Facts */
/** @typedef {import("./status.js").StatusInfo} StatusInfo */
/** @typedef {import("./lyrics_slot.js").LyricsSlot} LyricsSlot */
/** @typedef {import("./tile_views.js").ExtraViews} ExtraViews */
/** @typedef {import("./setup_store.js").DisplayPrefs} DisplayPrefs */

/**
 * The relay's `/recent` answer once fetched (none before, which draws no
 * covers), and its age, as idle and a Recent wall tile read it.
 * @typedef {object} RecentHeld
 * @property {RecentAnswer | undefined} recent
 * @property {number} nowMs  the page's monotonic clock
 * @property {number} sinceMs  how long ago the answer arrived
 * @property {() => void} [lost]  told when a cover fails its retry too
 */

/**
 * What the idle wall needs: the answer held and the grid for the screen.
 * @typedef {RecentHeld & {grid: WallGrid}} WallData
 */

/**
 * What one draw needs: the event's view, the live position, the records
 * fetched for its key so far, the setup it is drawn in, and the page's
 * clock and timers (without them the lyrics pane takes no
 * drag or wheel input).
 * @typedef {object} DrawData
 * @property {View} view
 * @property {number} positionSeconds
 * @property {LyricsDoc} [lyrics]
 * @property {ArtistInfo} [artist]
 * @property {AlbumInfo} [album]  the album notes, checked (steps.js)
 * @property {SongInfo} [song]  the song notes, checked (steps.js)
 * @property {Facts} [facts]  the shown key's Track facts (answer_keepers.js)
 * @property {boolean} [factsFailed]  whether asking for the shown key's
 *   Track facts brought no good answer (a 404, a 503, a network error, a
 *   malformed answer); absent or false while still asking
 * @property {StatusInfo} [status]  the newest Status answer
 * @property {RecentHeld} [recent]  the recent albums, for a Recent wall tile
 * @property {number} [epochMs]  the device's clock, for "First play today";
 *   absent reads Date.now()
 * @property {string[]} [cells]  the setup, a view per cell; the default
 *   (Cover and Lyrics) when absent
 * @property {import("./steps.js").Settled} [settled]  the records a fetch
 *   for this key has settled; absent, none has, so a flagged record not
 *   held is on its way
 * @property {PageHost} [host]
 * @property {WallData} [wall]  read only while idle
 * @property {DisplayPrefs} [display]  visual display preferences; defaults when omitted
 */

/**
 * What a root shows now, kept between draws so each one can skip the work
 * an earlier one already did.
 * @typedef {object} RootState
 * @property {Map<string, string>} modifiers  each class prefix's value
 * @property {HTMLElement | null} backdrop  the ambient backdrop layer, kept first in root
 * @property {CoverView | null} cover
 * @property {LyricsSlot} lyrics  the Lyrics view's pane
 * @property {Built | null} artist
 * @property {ExtraViews} extras  round two's views
 * @property {Built | null} wall  the cover wall, while idle
 */

/** @type {WeakMap<HTMLElement, RootState>} */
const roots = new WeakMap();

/**
 * `root`'s state, made on its first draw.
 * @param {HTMLElement} root
 * @returns {RootState}
 */
function stateOf(root) {
  let state = roots.get(root);
  if (!state) {
    state = {
      modifiers: new Map(),
      backdrop: null,
      cover: null,
      lyrics: lyricsSlot(),
      artist: null,
      extras: extraViews(),
      wall: null,
    };
    roots.set(root, state);
  }
  return state;
}

const AMBIENT_BLOB_COUNT = 3;

/**
 * Mount the ambient backdrop layer once as `root`'s first child, keeping it
 * outside tile and wall teardown so animations never reset across draws.
 * @param {HTMLElement} root
 * @param {RootState} held
 */
function ensureBackdrop(root, held) {
  if (held.backdrop) {
    return;
  }
  const doc = root.ownerDocument;
  const backdrop = element(doc, "div", "ambient-backdrop");
  backdrop.setAttribute("aria-hidden", "true");
  for (let i = 1; i <= AMBIENT_BLOB_COUNT; i += 1) {
    backdrop.append(element(doc, "div", `ambient-blob ambient-blob-${i}`));
  }
  root.prepend(backdrop);
  held.backdrop = backdrop;
}

/**
 * Sync the `pref-*` classes on `root` from `display` (or defaults).
 * @param {HTMLElement} root
 * @param {DisplayPrefs | undefined} display
 */
function syncDisplayPrefs(root, display) {
  const prefs = display ?? DEFAULT_DISPLAY_PREFS;
  root.classList.toggle("pref-adaptive", prefs.adaptiveColor);
  root.classList.toggle("pref-ambient", prefs.ambientBackdrop);
  root.classList.toggle("pref-vinyl", prefs.vinylSleeve);
  root.classList.toggle("pref-karaoke", prefs.karaokeFill);
  root.classList.toggle("pref-focus", prefs.focusLyrics);
  root.classList.toggle("pref-stats", prefs.visualStats);
}

/**
 * Draw `step` for `state` into `root`.
 * @param {HTMLElement} root
 * @param {Step} step
 * @param {string} state
 * @param {DrawData} data
 * @returns {string[]}  the views drawn, in tile order, leaving out a cell
 *   that shows its note or waits for its record; none while idle
 */
export function draw(root, step, state, data) {
  // An artist step whose record has not arrived (or was refused) is large art.
  const shown = step === "artist" && !data.artist ? "art" : step;
  const held = stateOf(root);
  ensureBackdrop(root, held);
  syncDisplayPrefs(root, data.display);
  setModifier(root, held, "step-", shown);
  setModifier(root, held, "state-", state);
  if (shown === "idle") {
    clearTrack(root, held);
    placeWall(root, held, data.wall, data.host?.after);
    return [];
  }
  dropWall(held);
  const settled = data.settled ?? {};
  const states = recordStates(data.view, data, settled);
  const cells = data.cells ?? [...DEFAULT_CELLS];
  const mediaType = /** @type {Track} */ (data.view.track).media_type;
  const hasRealLyrics = lyricsStep(shown) && (!!data.lyrics || !settled.lyrics);
  const podcastNotesFallback = wantsPodcastNotesFallback(
    data.view,
    mediaType,
    cells,
  );
  const lyricsShowsNotes = podcastNotesFallback && states.song === "held";
  const available = {
    // The step says the frame flags lyrics; on their way they draw their
    // pane, which fills when they land, and a fetch that brought none
    // leaves the Lyrics cell its note.
    lyrics: hasRealLyrics || lyricsShowsNotes,
    artist: states.artist === "held",
    album: states.album === "held",
    song: states.song === "held",
    facts: !!data.view.key,
  };
  const loading = {
    lyrics: podcastNotesFallback && states.song === "loading",
    artist: states.artist === "loading",
    album: states.album === "loading",
    song: states.song === "loading",
  };
  const resolved = resolveTiles(cells, available, loading);
  const tiles = placeTiles(root, resolved, root.ownerDocument);
  // A waiting cell keeps its tile, empty: no view and no note yet.
  const drawn = resolved.tiles.filter(
    (v) => !resolved.blank.includes(v) && !resolved.waiting.includes(v),
  );
  const has = (/** @type {string} */ view) => drawn.includes(view);
  /** @param {string} view  its tile; none when not drawn, which takes it down */
  const tileOf = (view) =>
    has(view) ? tiles[resolved.tiles.indexOf(view)] : undefined;
  // A missing `ended` (an older relay) reads as false.
  const ended = data.view.ended === true;
  // A lyrics pane holds the end mark (a bare Lyrics over cover has none);
  // with neither, the caption does.
  const hasLyrics = hasRealLyrics && (has("lyrics") || has("lyrics-over"));
  placeCover(held, tileOf("cover"), data, ended && !hasLyrics);
  const footer = !has("cover");
  placeLyrics(
    held,
    lyricsShowsNotes ? undefined : tileOf("lyrics"),
    shown,
    data,
    footer,
  );
  placeArtist(held, tileOf("artist"), data);
  const extraTileOf = (/** @type {string} */ view) =>
    view === "song" && lyricsShowsNotes ? tileOf("lyrics") : tileOf(view);
  placeExtraViews(held.extras, extraTileOf, shown, data, footer);
  placeNotes(tiles, resolved.tiles, resolved.blank, mediaType);
  return drawn;
}

/**
 * Whether the Lyrics cell falls back to Episode notes: a podcast episode
 * with no transcript, a flagged `/song` record, and a Lyrics cell without a
 * Song cell alongside it.
 * @param {View} view
 * @param {string | undefined} mediaType
 * @param {string[]} cells
 * @returns {boolean}
 */
function wantsPodcastNotesFallback(view, mediaType, cells) {
  return (
    mediaType === "podcast" &&
    view.lyrics === "none" &&
    view.song === true &&
    cells.includes("lyrics") &&
    !cells.includes("song")
  );
}

/**
 * Whether `step` draws lyrics.
 * @param {Step} step
 * @returns {boolean}
 */
function lyricsStep(step) {
  return step === "timed" || step === "untimed";
}

/**
 * Set `root`'s class starting with `prefix` to `prefix + value`, touching
 * the class list only when the value differs from the last one set.
 * @param {HTMLElement} root
 * @param {RootState} held
 * @param {string} prefix
 * @param {string} value
 */
function setModifier(root, held, prefix, value) {
  const old = held.modifiers.get(prefix);
  if (old === value) {
    return;
  }
  if (old !== undefined) {
    root.classList.remove(prefix + old);
  }
  root.classList.add(prefix + value);
  held.modifiers.set(prefix, value);
}

/**
 * Take down every view and the tiles, for idle.
 * @param {HTMLElement} root
 * @param {RootState} held
 */
function clearTrack(root, held) {
  placeCover(held, undefined);
  dropLyricsPane(held.lyrics);
  placeArtist(held, undefined);
  dropExtraViews(held.extras);
  clearTiles(root);
}

/**
 * The Cover view in `tile`, brought to the position; taken down when the
 * setup draws no Cover.
 * @param {RootState} held
 * @param {HTMLElement | undefined} tile
 * @param {DrawData} [data]  read only with a tile
 * @param {boolean} [endMark]  whether the caption draws the end mark
 */
function placeCover(held, tile, data, endMark = false) {
  if (!tile) {
    if (held.cover) {
      disposeCover(held.cover);
      held.cover.node.remove();
    }
    held.cover = null;
    return;
  }
  const { view, positionSeconds, host } = /** @type {DrawData} */ (data);
  held.cover ??= coverView(tile.ownerDocument);
  seat(tile, held.cover.node);
  updateCover(held.cover, view, positionSeconds, endMark, host?.after);
}

/**
 * The Lyrics view in `tile` (lyrics_slot.js); taken down when the
 * setup draws no Lyrics.
 * @param {RootState} held
 * @param {HTMLElement | undefined} tile
 * @param {Step} shown  timed or untimed whenever there is a tile
 * @param {DrawData} data
 * @param {boolean} footer  whether it shows the title and timer (no Cover)
 */
function placeLyrics(held, tile, shown, data, footer) {
  if (!tile) {
    dropLyricsPane(held.lyrics);
    return;
  }
  const step = /** @type {"timed" | "untimed"} */ (shown);
  placeLyricsPane(held.lyrics, tile, step, data, footer);
}

/**
 * The Artist view in `tile`, rebuilt for a new key or record; taken down
 * when the setup draws no Artist.
 * @param {RootState} held
 * @param {HTMLElement | undefined} tile
 * @param {DrawData} [data]  read only with a tile, which needs its record
 */
function placeArtist(held, tile, data) {
  if (!tile) {
    held.artist?.node.remove();
    held.artist = null;
    return;
  }
  const { view, artist } = /** @type {DrawData} */ (data);
  const key = /** @type {string} */ (view.key);
  const info = /** @type {ArtistInfo} */ (artist);
  held.artist = rebuilt(tile, held.artist, [key, info], () =>
    artistPanel(tile.ownerDocument, key, info),
  );
  seat(tile, held.artist.node);
}

/**
 * Take down the cover wall, on leaving idle or losing its answer.
 * @param {RootState} held
 */
function dropWall(held) {
  held.wall?.node.remove();
  held.wall = null;
}

/**
 * The idle screen: the cover wall for the answer held, rebuilt only for a
 * new answer or grid (a turned screen), else brought to the time; nothing before the
 * answer arrives.
 * @param {HTMLElement} root
 * @param {RootState} held
 * @param {WallData | undefined} wall
 * @param {PageHost["after"]} [after]  the page's timer, for a cover's retry
 */
function placeWall(root, held, wall, after) {
  const recent = wall?.recent;
  if (!wall || !recent) {
    dropWall(held);
    return;
  }
  const { grid } = wall;
  const before = held.wall;
  const sign = [recent, grid.cols, grid.rows, grid.size];
  held.wall = rebuilt(root, before, sign, () =>
    wallPane(root.ownerDocument, recent, grid, wall, after),
  );
  if (held.wall === before) {
    updateWall(held.wall.node, recent, wall, after);
  }
}
