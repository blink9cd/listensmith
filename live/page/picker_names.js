// The picker's words: each layout's name under its drawing
// and each view's name on screen.

/** Each layout's name on its button. @type {Readonly<Record<string, string>>} */
export const LAYOUT_NAMES = Object.freeze({
  one: "One",
  two: "Two",
  three: "Three",
  four: "Four",
});

/** Each view's name on screen. @type {Readonly<Record<string, string>>} */
export const VIEW_NAMES = Object.freeze({
  lyrics: "Lyrics",
  cover: "Cover",
  artist: "Artist",
  facts: "Track facts",
  album: "Album",
  "artist-album": "Artist and album",
  "lyrics-over": "Lyrics over cover",
  wall: "Recent wall",
  status: "Status",
  song: "Song",
  history: "History",
});
