// Round two's views in their tiles: Track facts, Album, Song, Artist and
// album, Status, Lyrics over cover, and Recent wall. render.js resolves the
// tiles and hands each view its tile here, or none when it is not drawn
// (not in the setup, or its cell showing its note or waiting for its
// record), which takes it down. Like round one's, each view is rebuilt only
// when its own inputs change and is moved, never rebuilt, when its tile
// moves; DOM work only, with no fetches or timers of its own.
import { artistAlbumView, albumPanel } from "./album_view.js";
import { factsLines, factsPanel } from "./facts.js";
import { historyPanel } from "./history.js";
import { seat } from "./lyrics_slot.js";
import {
  disposeLyricsOver,
  lyricsOverView,
  updateLyricsOver,
} from "./lyrics_over.js";
import { rebuilt } from "./panes.js";
import { songPanel } from "./song.js";
import { statusPanel } from "./status.js";
import { parseRecent } from "./wall.js";
import { disposeWallTile, updateWallTile, wallTileView } from "./wall_tile.js";

/** @typedef {import("./album.js").AlbumInfo} AlbumInfo */
/** @typedef {import("./song.js").SongInfo} SongInfo */
/** @typedef {import("./panes.js").Built} Built */
/** @typedef {import("./render.js").DrawData} DrawData */
/** @typedef {import("./steps.js").Step} Step */
/** @typedef {import("./steps.js").Track} Track */
/** @typedef {import("./lyrics_over.js").LyricsOver} LyricsOver */
/** @typedef {import("./wall_tile.js").WallTile} WallTile */

/**
 * What round two's views show now, kept between draws.
 * @typedef {object} ExtraViews
 * @property {Built | null} facts
 * @property {Built | null} album
 * @property {Built | null} song
 * @property {Built | null} artistAlbum
 * @property {Built | null} status
 * @property {Built | null} history
 * @property {LyricsOver | null} over
 * @property {WallTile | null} wall
 */

/** The views built whole from their inputs, by their ExtraViews field. */
const BUILT_VIEWS = Object.freeze({
  facts: "facts",
  album: "album",
  song: "song",
  artistAlbum: "artist-album",
  status: "status",
  history: "history",
});

/** @returns {ExtraViews} none shown */
export function extraViews() {
  return {
    facts: null,
    album: null,
    song: null,
    artistAlbum: null,
    status: null,
    history: null,
    over: null,
    wall: null,
  };
}

/**
 * Each built view's inputs and builder, for one draw: `signature` is
 * compared field by field, and `make` builds the view in `doc`.
 * @param {DrawData} data
 * @returns {Record<string, {signature: unknown[], make: (doc: Document) => HTMLElement}>}
 */
function builtSpecs(data) {
  const { view, artist, album, song, status, facts } = data;
  const failed = !!data.factsFailed;
  const track = /** @type {Track} */ (view.track);
  const epochMs = data.epochMs ?? Date.now();
  // The day, so "First play today" turns into a date at midnight, and a slow
  // piece's time gains its day.
  const day = new Date(epochMs).toDateString();
  const lines = () => (facts ? factsLines(facts, epochMs) : []);
  const albumTracks = facts?.albumTracks ?? null;
  const art = !!view.art;
  const songLabel = track.media_type === "podcast" ? "Episode notes" : null;
  return {
    facts: {
      signature: [view.key, art, track.title, track.artist, facts, day, failed],
      make: (doc) => factsPanel(doc, view, lines(), failed, facts?.monthly),
    },
    album: {
      signature: [view.key, art, track.title, album, albumTracks],
      make: (doc) =>
        albumPanel(doc, view, /** @type {AlbumInfo} */ (album), albumTracks),
    },
    song: {
      signature: [song, songLabel],
      make: (doc) => songPanel(doc, /** @type {SongInfo} */ (song), songLabel),
    },
    artistAlbum: {
      signature: [view.key, art, track.title, artist, album, albumTracks],
      make: (doc) => artistAlbumView(doc, view, artist, album, albumTracks),
    },
    status: {
      signature: [status, day],
      make: (doc) => statusPanel(doc, status, epochMs),
    },
    history: {
      signature: [
        view.key,
        art,
        view.state,
        track.title,
        track.artist,
        data.recent?.recent ?? null,
      ],
      make: (doc) =>
        historyPanel(doc, view, parseRecent(data.recent?.recent).tracks),
    },
  };
}

/**
 * Draw each round-two view into its tile, or take it down.
 * @param {ExtraViews} held
 * @param {(view: string) => HTMLElement | undefined} tileOf
 * @param {Step} shown  the step drawn; Lyrics over cover draws its pane only
 *   on timed or untimed
 * @param {DrawData} data
 * @param {boolean} footer  whether a lyrics pane shows the title and timer
 */
export function placeExtraViews(held, tileOf, shown, data, footer) {
  /** @type {ReturnType<typeof builtSpecs> | null} */
  let specs = null;
  for (const [field, id] of Object.entries(BUILT_VIEWS)) {
    const name = /** @type {keyof typeof BUILT_VIEWS} */ (field);
    const tile = tileOf(id);
    // Worked out only when one of these views has a tile.
    specs ??= tile ? builtSpecs(data) : null;
    held[name] = tile
      ? placeBuilt(
          tile,
          held[name],
          /** @type {NonNullable<typeof specs>} */ (specs)[name],
        )
      : drop(held[name]);
  }
  scrollLitTrack(held.album);
  scrollLitTrack(held.artistAlbum);
  placeOver(held, tileOf("lyrics-over"), shown, data, footer);
  placeWallTile(held, tileOf("wall"), data);
}

/**
 * Take a built view down.
 * @param {Built | null} built
 * @returns {null}
 */
function drop(built) {
  built?.node.remove();
  return null;
}

/**
 * A built view in `tile`, rebuilt only for a new signature. A fresh build
 * is marked, so the Album view can scroll its lit track once.
 * @param {HTMLElement} tile
 * @param {Built | null} built
 * @param {{signature: unknown[], make: (doc: Document) => HTMLElement}} spec
 * @returns {Built}
 */
function placeBuilt(tile, built, spec) {
  const next = rebuilt(tile, built, spec.signature, () => {
    const node = spec.make(tile.ownerDocument);
    fresh.add(node);
    return node;
  });
  seat(tile, next.node);
  return next;
}

/** Views built since their last draw, so a scroll happens once per build. */
const fresh = new WeakSet();

/**
 * On a fresh Album or Artist and album view, its lit track centered in its
 * track list by the list's own scrollTop: scrollIntoView would scroll every
 * ancestor too, the tiles and the page included.
 * @param {Built | null} built
 */
function scrollLitTrack(built) {
  if (!built || !fresh.delete(built.node)) {
    return;
  }
  const lit = /** @type {HTMLElement | null} */ (
    built.node.querySelector(".album-tracks > .is-playing")
  );
  if (!lit) {
    return;
  }
  const list = /** @type {HTMLElement} */ (lit.parentElement);
  list.scrollTop += middle(lit) - middle(list);
}

/**
 * The vertical middle of `node` on the screen, in CSS pixels.
 * @param {HTMLElement} node
 * @returns {number}
 */
function middle(node) {
  const { top, height } = node.getBoundingClientRect();
  return top + height / 2;
}

/**
 * Lyrics over cover in `tile`; taken down, its pane stops its timers.
 * @param {ExtraViews} held
 * @param {HTMLElement | undefined} tile
 * @param {Step} shown
 * @param {DrawData} data
 * @param {boolean} footer
 */
function placeOver(held, tile, shown, data, footer) {
  if (!tile) {
    if (held.over) {
      disposeLyricsOver(held.over);
      held.over.node.remove();
    }
    held.over = null;
    return;
  }
  held.over ??= lyricsOverView(tile.ownerDocument);
  seat(tile, held.over.node);
  updateLyricsOver(held.over, shown, data, footer);
}

/**
 * Recent wall in `tile`; taken down, it stops watching its size.
 * @param {ExtraViews} held
 * @param {HTMLElement | undefined} tile
 * @param {DrawData} data
 */
function placeWallTile(held, tile, data) {
  if (!tile) {
    if (held.wall) {
      disposeWallTile(held.wall);
      held.wall.node.remove();
    }
    held.wall = null;
    return;
  }
  held.wall ??= wallTileView(tile.ownerDocument, data.host?.redraw);
  seat(tile, held.wall.node);
  updateWallTile(held.wall, data.view, data.recent, data.host?.after);
}

/**
 * Take every round-two view down, for idle.
 * @param {ExtraViews} held
 */
export function dropExtraViews(held) {
  for (const field of Object.keys(BUILT_VIEWS)) {
    const name = /** @type {keyof typeof BUILT_VIEWS} */ (field);
    held[name] = drop(held[name]);
  }
  const none = /** @type {DrawData} */ ({});
  placeOver(held, undefined, "idle", none, false);
  placeWallTile(held, undefined, none);
}
