// The picker: the button a tap shows for a few seconds; the panel
// titled Layout, with a drawn button for each layout and a drawing of
// the current one whose cells each open the list of views; and the
// setup chosen at start (the address, else storage, else Cover and Lyrics),
// each change written to the address and storage together. A storage
// that refuses leaves every change on the page it was made on.
import assert from "node:assert/strict";
import test from "node:test";

import {
  fakeHost,
  makeRoot,
  memoryStorage,
  refusingStorage,
  text,
} from "./live_test_helpers.mjs";
import {
  PICKER_BUTTON_MS,
  listenTaps,
  pickerButton,
  startPicker,
} from "./picker.js";
import { CELLS_KEY, DISPLAY_KEY, SWAPS_KEY } from "./setup_store.js";

const PAGE = "http://192.0.2.10:8710/live/";

/** A picker in a fresh document, with fake seams; returns them all. */
function picker({ storage = memoryStorage(), search = "" } = {}) {
  const { dom, root } = makeRoot();
  const doc = dom.window.document;
  const host = fakeHost();
  const seams = {
    parent: doc.body,
    host,
    storage,
    query: search,
    redraws: 0,
    copied: [],
    search: () => seams.query,
    replaceSearch: (next) => {
      seams.query = next;
    },
    redraw: () => {
      seams.redraws += 1;
    },
    address: () => `${PAGE}${seams.query}`,
    copy: async (address) => {
      seams.copied.push(address);
    },
  };
  const started = startPicker(doc, seams);
  return { dom, doc, root, host, seams, storage, started };
}

/** Tap, then tap the button, opening the panel. */
function open(doc, started) {
  started.tap();
  doc.querySelector(".picker-button").click();
}

/** The open panel's buttons of `className`. */
function buttons(doc, className) {
  return [...doc.querySelectorAll(`.picker .${className}`)];
}

/** Which of `nodes` carry aria-current, as their text. */
function current(nodes) {
  return nodes
    .filter((n) => n.getAttribute("aria-current") === "true")
    .map(text);
}

/** The stored setup, parsed. */
function stored(storage) {
  return JSON.parse(storage.items.get(CELLS_KEY) ?? "null");
}

test("a tap shows the button, and it hides after PICKER_BUTTON_MS", () => {
  const { doc, host, started } = picker();
  const button = doc.querySelector(".picker-button");
  assert.equal(button.hidden, true);
  started.tap();
  assert.equal(button.hidden, false);
  host.advance(PICKER_BUTTON_MS - 1);
  assert.equal(button.hidden, false);
  host.advance(1);
  assert.equal(button.hidden, true);
});

test("a second tap restarts the button's wait, never adds a timer", () => {
  const { doc, host, started } = picker();
  started.tap();
  host.advance(PICKER_BUTTON_MS - 1000);
  started.tap();
  assert.equal(host.pending(), 1);
  host.advance(1000);
  assert.equal(doc.querySelector(".picker-button").hidden, false);
});

test("the button is a grid icon named Layout, drawn with no style", () => {
  const { doc } = picker();
  const button = doc.querySelector(".picker-button");
  assert.equal(button.getAttribute("type"), "button");
  assert.equal(button.getAttribute("aria-label"), "Layout");
  const icon = button.querySelector("svg");
  assert.equal(icon.getAttribute("aria-hidden"), "true");
  assert.equal(icon.querySelectorAll("rect").length, 4);
  assert.equal(doc.querySelector("[style]"), null);
});

test("the panel is titled Layout, with four drawn layout buttons", () => {
  const { doc, started } = picker();
  open(doc, started);
  const panel = doc.querySelector(".picker");
  assert.equal(text(panel.querySelector(".picker-title")), "Layout");
  assert.equal(panel.getAttribute("aria-label"), "Layout");
  const layouts = buttons(doc, "picker-layout");
  assert.deepEqual(layouts.map(text), ["One", "Two", "Three", "Four"]);
  assert.deepEqual(current(layouts), ["Two"]);
  layouts.forEach((button, i) => {
    assert.equal(button.type, "button");
    const drawings = button.querySelectorAll("svg.layout-drawing");
    assert.equal(drawings.length, 2);
    for (const drawing of drawings) {
      assert.equal(drawing.querySelectorAll("rect").length, i + 1);
    }
    // The word under the drawing.
    assert.equal(button.lastElementChild.className, "picker-layout-name");
  });
  // Opening hides the button until the next tap.
  assert.equal(doc.querySelector(".picker-button").hidden, true);
  assert.equal(doc.querySelector("[style]"), null);
});

test("the current layout is drawn with each cell a button naming its view", () => {
  const { doc, started } = picker({ search: "?cells=album,lyrics-over,wall" });
  open(doc, started);
  const grid = doc.querySelector(".picker .picker-cells");
  assert.ok(grid.classList.contains("shape-three"));
  const cells = buttons(doc, "picker-cell");
  assert.deepEqual(cells.map(text), [
    "Album",
    "Lyrics over cover",
    "Recent wall",
  ]);
  for (const cell of cells) {
    assert.equal(cell.type, "button");
    assert.equal(cell.getAttribute("aria-expanded"), "false");
  }
  assert.equal(doc.querySelector(".picker-views"), null);
});

test("a tap while the panel is open closes it", () => {
  const { doc, started } = picker();
  open(doc, started);
  started.tap();
  assert.equal(doc.querySelector(".picker"), null);
  assert.equal(doc.querySelector(".picker-button").hidden, true);
});

test("going idle hides the button and cancels its wait", () => {
  const { doc, host, started } = picker();
  started.tap();
  started.setIdle(true);
  assert.equal(doc.querySelector(".picker-button").hidden, true);
  assert.equal(host.pending(), 0);
});

test("going idle closes an open panel; staying idle leaves a new one", () => {
  const { doc, started } = picker();
  open(doc, started);
  started.setIdle(true);
  assert.equal(doc.querySelector(".picker"), null);
  // Only the step into idle closes it: a panel opened on the wall stays.
  open(doc, started);
  started.setIdle(true);
  assert.notEqual(doc.querySelector(".picker"), null);
  started.setIdle(false);
  assert.notEqual(doc.querySelector(".picker"), null);
  started.setIdle(true);
  assert.equal(doc.querySelector(".picker"), null);
});

test("nothing kept: Cover and Lyrics, the address rewritten to carry them", () => {
  const { started, seams, storage } = picker();
  assert.deepEqual(started.cells(), ["cover", "lyrics"]);
  assert.equal(seams.query, "?cells=cover,lyrics");
  // The default is not written: only a setup chosen or linked is kept.
  assert.equal(storage.items.has(CELLS_KEY), false);
});

test("a ?cells= address is shown and becomes the kept setup", () => {
  const storage = memoryStorage({ [CELLS_KEY]: '["wall"]' });
  const { started, seams } = picker({
    storage,
    search: "?awake=always&cells=song,album",
  });
  assert.deepEqual(started.cells(), ["song", "album"]);
  assert.deepEqual(stored(storage), ["song", "album"]);
  assert.equal(seams.query, "?awake=always&cells=song,album");
});

test("with no usable ?cells=, the kept setup shows", () => {
  for (const search of ["", "?cells=cover,cover", "?cells=kitchen"]) {
    const storage = memoryStorage({ [CELLS_KEY]: '["wall","status"]' });
    const { started, seams } = picker({ storage, search });
    assert.deepEqual(started.cells(), ["wall", "status"], search);
    assert.equal(seams.query, "?cells=wall,status", search);
  }
});

test("an old ?layout= link is ignored and dropped from the address", () => {
  const { started, seams } = picker({ search: "?layout=Kitchen&awake=never" });
  assert.deepEqual(started.cells(), ["cover", "lyrics"]);
  assert.equal(seams.query, "?awake=never&cells=cover,lyrics");
});

test("retired swaps are removed on start", () => {
  const storage = memoryStorage({ [SWAPS_KEY]: '{"Kitchen":["wall"]}' });
  picker({ storage });
  assert.equal(storage.items.has(SWAPS_KEY), false);
});

test("tapping a cell lists the views, its own marked, others' left out", () => {
  const { doc, started } = picker();
  open(doc, started);
  buttons(doc, "picker-cell")[0].click();
  assert.equal(
    buttons(doc, "picker-cell")[0].getAttribute("aria-expanded"),
    "true",
  );
  const list = doc.querySelector(".picker .picker-views");
  assert.equal(list.getAttribute("aria-label"), "Views");
  const views = buttons(doc, "picker-view");
  // Lyrics shows in the other cell, so it is not offered.
  assert.deepEqual(views.map(text), [
    "Cover",
    "Artist",
    "Track facts",
    "Album",
    "Artist and album",
    "Lyrics over cover",
    "Recent wall",
    "Status",
    "Song",
    "History",
  ]);
  assert.deepEqual(current(views), ["Cover"]);
});

test("picking a view sets the cell, closes the list, and keeps it", () => {
  const { doc, started, seams, storage } = picker({ search: "?awake=always" });
  open(doc, started);
  buttons(doc, "picker-cell")[1].click();
  const song = buttons(doc, "picker-view").find((b) => text(b) === "Song");
  song.click();
  assert.deepEqual(started.cells(), ["cover", "song"]);
  assert.deepEqual(stored(storage), ["cover", "song"]);
  assert.equal(seams.query, "?awake=always&cells=cover,song");
  assert.equal(seams.redraws, 1);
  // The panel stays open, its list closed, the cell renamed.
  assert.equal(doc.querySelector(".picker-views"), null);
  assert.deepEqual(buttons(doc, "picker-cell").map(text), ["Cover", "Song"]);
});

test("tapping the open cell again, or another, moves or closes the list", () => {
  const { doc, started } = picker();
  open(doc, started);
  buttons(doc, "picker-cell")[0].click();
  buttons(doc, "picker-cell")[1].click();
  assert.deepEqual(current(buttons(doc, "picker-view")), ["Lyrics"]);
  buttons(doc, "picker-cell")[1].click();
  assert.equal(doc.querySelector(".picker-views"), null);
});

test("a bigger layout keeps the cells and adds the first views not shown", () => {
  const { doc, started, seams, storage } = picker();
  open(doc, started);
  buttons(doc, "picker-layout")[3].click();
  assert.deepEqual(started.cells(), ["cover", "lyrics", "artist", "facts"]);
  assert.deepEqual(stored(storage), started.cells());
  assert.equal(seams.query, "?cells=cover,lyrics,artist,facts");
  assert.equal(seams.redraws, 1);
  assert.deepEqual(current(buttons(doc, "picker-layout")), ["Four"]);
  assert.ok(
    doc.querySelector(".picker-cells").classList.contains("shape-four"),
  );
});

test("a smaller layout drops cells from the end", () => {
  const { doc, started } = picker({ search: "?cells=album,song,wall,status" });
  open(doc, started);
  buttons(doc, "picker-layout")[0].click();
  assert.deepEqual(started.cells(), ["album"]);
  assert.deepEqual(buttons(doc, "picker-cell").map(text), ["Album"]);
});

test("a changed layout closes an open list", () => {
  const { doc, started } = picker();
  open(doc, started);
  buttons(doc, "picker-cell")[0].click();
  buttons(doc, "picker-layout")[2].click();
  assert.equal(doc.querySelector(".picker-views"), null);
});

test("choosing a layout keeps focus on that layout's button", () => {
  const { doc, started } = picker();
  open(doc, started);
  buttons(doc, "picker-layout")[2].click();
  assert.equal(doc.activeElement, buttons(doc, "picker-layout")[2]);
});

test("tapping a cell keeps focus on that cell's button", () => {
  const { doc, started } = picker();
  open(doc, started);
  buttons(doc, "picker-cell")[1].click();
  assert.equal(doc.activeElement, buttons(doc, "picker-cell")[1]);
});

test("picking a view puts focus on the cell it set", () => {
  const { doc, started } = picker();
  open(doc, started);
  buttons(doc, "picker-cell")[1].click();
  buttons(doc, "picker-view")[2].click();
  assert.equal(doc.activeElement, buttons(doc, "picker-cell")[1]);
});

test("a storage that refuses keeps every change on this page", () => {
  const { doc, started, seams } = picker({
    storage: refusingStorage(),
    search: "?cells=wall",
  });
  assert.deepEqual(started.cells(), ["wall"]);
  open(doc, started);
  buttons(doc, "picker-layout")[1].click();
  assert.deepEqual(started.cells(), ["wall", "lyrics"]);
  assert.equal(seams.query, "?cells=wall,lyrics");
});

test("no storage at all starts on the default", () => {
  const { started } = picker({ storage: null });
  assert.deepEqual(started.cells(), ["cover", "lyrics"]);
});

test("Copy link copies the page's address with its current cells", async () => {
  const { doc, started, seams } = picker();
  open(doc, started);
  buttons(doc, "picker-layout")[0].click();
  doc.querySelector(".picker .picker-copy-button").click();
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(seams.copied, [`${PAGE}?cells=cover`]);
});

test("per-tile cycling and Use saved tiles are gone", () => {
  const { doc, started } = picker();
  open(doc, started);
  assert.equal(doc.querySelector(".picker-tile, .picker-reset"), null);
  assert.doesNotMatch(text(doc.querySelector(".picker")), /saved tiles/);
});

test("pickerButton's hide cancels its wait, and a click opens", () => {
  const { dom } = makeRoot();
  const doc = dom.window.document;
  const host = fakeHost();
  let opened = 0;
  const button = pickerButton(doc, host, () => {
    opened += 1;
  });
  button.show();
  button.hide();
  assert.equal(host.pending(), 0);
  assert.equal(button.node.hidden, true);
  button.node.click();
  assert.equal(opened, 1);
});

test("a tap on the page reports, but lyrics pane and time bar are ignored", () => {
  const { dom, root } = makeRoot();
  const doc = dom.window.document;
  const cover = doc.createElement("section");
  const pane = doc.createElement("div");
  pane.className = "lyrics-pane";
  const line = doc.createElement("p");
  pane.append(line);
  const bar = doc.createElement("div");
  bar.className = "time-bar";
  root.append(cover, pane, bar);
  let taps = 0;
  listenTaps(root, () => {
    taps += 1;
  });
  cover.click();
  root.click();
  line.click();
  bar.click();
  assert.equal(taps, 2);
});

const DEFAULT_PREFS = {
  adaptiveColor: true,
  ambientBackdrop: true,
  vinylSleeve: false,
  karaokeFill: false,
  focusLyrics: false,
  visualStats: true,
  mediaFilter: "both",
};

test("display() returns defaults when storage is empty, and reads stored values", () => {
  const { started } = picker();
  assert.deepEqual(started.display(), DEFAULT_PREFS);
  // Returns a fresh copy so callers cannot mutate internal state.
  started.display().vinylSleeve = true;
  assert.deepEqual(started.display(), DEFAULT_PREFS);

  const storedPrefs = {
    ...DEFAULT_PREFS,
    adaptiveColor: false,
    vinylSleeve: true,
    karaokeFill: true,
    focusLyrics: true,
  };
  const storage = memoryStorage({ [DISPLAY_KEY]: JSON.stringify(storedPrefs) });
  const fromStore = picker({ storage });
  assert.deepEqual(fromStore.started.display(), storedPrefs);
});

test("opening the picker renders Display toggles with accurate aria-pressed", () => {
  const { doc, started } = picker();
  open(doc, started);
  const section = doc.querySelector(".picker .picker-display");
  assert.notEqual(section, null);
  const toggles = buttons(doc, "picker-toggle");
  assert.deepEqual(toggles.map(text), [
    "Adaptive colors",
    "Ambient backdrop",
    "Vinyl sleeve",
    "Karaoke fill",
    "Focus lyrics",
    "Visual stats",
  ]);
  assert.deepEqual(
    toggles.map((b) => b.getAttribute("aria-pressed")),
    ["true", "true", "false", "false", "false", "true"],
  );
  for (const toggle of toggles) {
    assert.equal(toggle.type, "button");
  }
  assert.equal(doc.querySelector("[style]"), null);

  const storage = memoryStorage({
    [DISPLAY_KEY]: JSON.stringify({
      adaptiveColor: false,
      ambientBackdrop: false,
      vinylSleeve: true,
      karaokeFill: true,
      focusLyrics: true,
      visualStats: false,
    }),
  });
  const saved = picker({ storage });
  open(saved.doc, saved.started);
  assert.deepEqual(
    buttons(saved.doc, "picker-toggle").map((b) =>
      b.getAttribute("aria-pressed"),
    ),
    ["false", "false", "true", "true", "true", "false"],
  );
});

test("clicking a display toggle flips state, stores, redraws, and keeps focus", () => {
  const { doc, started, seams, storage } = picker();
  open(doc, started);
  const queryBefore = seams.query;
  const checkToggle = (index, expected, pressed, redraws) => {
    buttons(doc, "picker-toggle")[index].click();
    assert.deepEqual(started.display(), expected);
    assert.deepEqual(JSON.parse(storage.items.get(DISPLAY_KEY)), expected);
    assert.equal(seams.redraws, redraws);
    assert.equal(doc.activeElement, buttons(doc, "picker-toggle")[index]);
    assert.equal(
      buttons(doc, "picker-toggle")[index].getAttribute("aria-pressed"),
      pressed,
    );
    assert.equal(seams.query, queryBefore);
  };
  const afterVinyl = { ...DEFAULT_PREFS, vinylSleeve: true };
  checkToggle(2, afterVinyl, "true", 1);
  assert.equal(doc.querySelector("[style]"), null);
  const afterKaraoke = { ...afterVinyl, karaokeFill: true };
  checkToggle(3, afterKaraoke, "true", 2);
  const afterFocus = { ...afterKaraoke, focusLyrics: true };
  checkToggle(4, afterFocus, "true", 3);
  const afterAdaptive = { ...afterFocus, adaptiveColor: false };
  checkToggle(0, afterAdaptive, "false", 4);
  const afterStats = { ...afterAdaptive, visualStats: false };
  checkToggle(5, afterStats, "false", 5);
});
