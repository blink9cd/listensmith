// The picker: each device composes its own page. A tap on the page
// shows a small Layout button in a corner for PICKER_BUTTON_MS; tapping it
// opens a panel titled Layout with a button for each layout, drawn as it
// would draw on this screen over its name, the current one marked.
// Below, a drawing of the current layout whose cells are buttons naming
// their views: tapping one lists the views (its own marked, those shown in
// another cell left out), and picking one sets the cell. A changed
// layout keeps the first cells. Each change goes to the address's
// `?cells=` and the browser's storage together (setup_store.js),
// display toggles go to storage alone, and Copy link (copy_link.js) copies
// the address. The setup shown at
// start is the address's, else the kept one, else Cover and Lyrics. Each
// action rebuilds the panel and puts focus back on the control it came from
// (a picked view's, on its cell). The DOM is built with DOM calls alone,
// with no style attribute (the relay's CSP); picker.css places it.
import { copyLinkControl } from "./copy_link.js";
import {
  SHAPES,
  VIEWS,
  chooseCells,
  searchWithCells,
  shapeOf,
  withCount,
} from "./layouts.js";
import { layoutDrawings } from "./picker_drawings.js";
import { LAYOUT_NAMES, VIEW_NAMES } from "./picker_names.js";
import {
  forgetSwaps,
  readCells,
  readDisplayPrefs,
  writeCells,
  writeDisplayPrefs,
} from "./setup_store.js";

/** @typedef {import("./layouts.js").Shape} Shape */
/** @typedef {import("./setup_store.js").DisplayPrefs} DisplayPrefs */
/** @typedef {import("./setup_store.js").SetupStore} SetupStore */
/** @typedef {import("./copy_link.js").CopySeams} CopySeams */
/** @typedef {keyof DisplayPrefs} DisplayKey */

/** How long a tap shows the picker's button. */
export const PICKER_BUTTON_MS = 4000;

/** The title of the button and the panel. */
const TITLE = "Layout";
/** The name of a cell's list of views, for a screen reader. */
const VIEWS_LABEL = "Views";
/** The title of the display preferences section. */
const DISPLAY_TITLE = "Display";
/**
 * Per-device visual display options, in panel order.
 * @type {ReadonlyArray<readonly [DisplayKey, string]>}
 */
const DISPLAY_OPTIONS = Object.freeze([
  ["adaptiveColor", "Adaptive colors"],
  ["ambientBackdrop", "Ambient backdrop"],
  ["vinylSleeve", "Vinyl sleeve"],
  ["karaokeFill", "Karaoke fill"],
  ["focusLyrics", "Focus lyrics"],
  ["visualStats", "Visual stats"],
]);

const SVG_NS = "http://www.w3.org/2000/svg";
/** The icon's four squares: a 2 by 2 grid in a 24-unit box. */
const GRID_ORIGINS = Object.freeze([3, 13]);
const GRID_SQUARE = "8";

/**
 * The picker's seams: where it draws, its timer, its storage, the address,
 * and the clipboard.
 * @typedef {object} PickerSeams
 * @property {HTMLElement} parent  where the button and the panel go
 * @property {{after: (ms: number, run: () => void) => () => void}} host
 * @property {SetupStore | null} storage  null when the browser refuses it
 * @property {() => string} search  the address's query, `location.search`
 * @property {(search: string) => void} replaceSearch  replace it in place
 * @property {() => void} redraw  draw the page with the new setup
 * @property {CopySeams["address"]} address  the page's full address
 * @property {CopySeams["copy"]} copy  the clipboard's writeText
 */

/**
 * What the panel calls back with: a layout chosen, a cell tapped, a view
 * picked for a cell, or a display option toggled.
 * @typedef {object} PanelActions
 * @property {(shape: Shape) => void} layout
 * @property {(index: number) => void} cell
 * @property {(index: number, view: string) => void} view
 * @property {(key: DisplayKey, index: number) => void} toggle
 */

/**
 * The button's icon: four squares, drawn for the eye only.
 * @param {Document} doc
 * @returns {SVGSVGElement}
 */
function gridIcon(doc) {
  const svg = doc.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  for (const y of GRID_ORIGINS) {
    for (const x of GRID_ORIGINS) {
      const square = doc.createElementNS(SVG_NS, "rect");
      square.setAttribute("x", String(x));
      square.setAttribute("y", String(y));
      square.setAttribute("width", GRID_SQUARE);
      square.setAttribute("height", GRID_SQUARE);
      svg.append(square);
    }
  }
  return svg;
}

/**
 * A plain button with `className` and `label`, calling `onClick`.
 * @param {Document} doc
 * @param {string} className
 * @param {string} label
 * @param {() => void} onClick
 * @returns {HTMLButtonElement}
 */
function button(doc, className, label, onClick) {
  const node = doc.createElement("button");
  node.type = "button";
  node.className = className;
  node.textContent = label;
  node.addEventListener("click", onClick);
  return node;
}

/**
 * Mark `node` as the current choice of its group, or leave it unmarked.
 * @param {HTMLElement} node
 * @param {boolean} isCurrent
 */
function markCurrent(node, isCurrent) {
  if (isCurrent) {
    node.setAttribute("aria-current", "true");
  }
}

/**
 * The Layout button, hidden until shown; it hides itself PICKER_BUTTON_MS
 * after the last show, and a click hides it and opens the panel.
 * @param {Document} doc
 * @param {PickerSeams["host"]} host
 * @param {() => void} onOpen
 */
export function pickerButton(doc, host, onOpen) {
  const node = button(doc, "picker-button", "", () => {
    hide();
    onOpen();
  });
  node.setAttribute("aria-label", TITLE);
  node.append(gridIcon(doc));
  node.hidden = true;
  let cancel = () => {};
  const hide = () => {
    cancel();
    node.hidden = true;
  };
  const show = () => {
    cancel();
    node.hidden = false;
    cancel = host.after(PICKER_BUTTON_MS, hide);
  };
  return { node, show, hide };
}

/**
 * The four layout buttons, each its two drawings over its name.
 * @param {Document} doc
 * @param {Shape} shown  the current layout, marked
 * @param {PanelActions} act
 * @returns {HTMLElement}
 */
function layoutButtons(doc, shown, act) {
  const list = doc.createElement("ul");
  list.className = "picker-layouts";
  for (const shape of SHAPES) {
    const pick = button(doc, "picker-layout", "", () => act.layout(shape));
    const name = doc.createElement("span");
    name.className = "picker-layout-name";
    name.textContent = LAYOUT_NAMES[shape];
    pick.append(...layoutDrawings(doc, shape), name);
    markCurrent(pick, shape === shown);
    const item = doc.createElement("li");
    item.append(pick);
    list.append(item);
  }
  return list;
}

/**
 * The current layout drawn as a grid of cell buttons, each naming its view;
 * the grid takes the page's own `shape-*` class, so live.css lays it out as
 * the tiles are, on this screen's orientation.
 * @param {Document} doc
 * @param {string[]} cells
 * @param {number | null} opened  the cell whose list is open
 * @param {PanelActions} act
 * @returns {HTMLElement}
 */
function cellButtons(doc, cells, opened, act) {
  const grid = doc.createElement("div");
  grid.className = `picker-cells shape-${shapeOf(cells)}`;
  cells.forEach((view, index) => {
    const cell = button(doc, "picker-cell", VIEW_NAMES[view], () =>
      act.cell(index),
    );
    cell.setAttribute("aria-expanded", String(index === opened));
    grid.append(cell);
  });
  return grid;
}

/**
 * Cell `index`'s list: every view not shown in another cell, in VIEWS
 * order, its own marked.
 * @param {Document} doc
 * @param {string[]} cells
 * @param {number} index
 * @param {PanelActions} act
 * @returns {HTMLElement}
 */
function viewList(doc, cells, index, act) {
  const list = doc.createElement("ul");
  list.className = "picker-views";
  list.setAttribute("aria-label", VIEWS_LABEL);
  const own = cells[index];
  for (const view of VIEWS.filter((v) => v === own || !cells.includes(v))) {
    const pick = button(doc, "picker-view", VIEW_NAMES[view], () =>
      act.view(index, view),
    );
    markCurrent(pick, view === own);
    const item = doc.createElement("li");
    item.append(pick);
    list.append(item);
  }
  return list;
}

/**
 * Per-device display toggles in `DISPLAY_OPTIONS` order.
 * @param {Document} doc
 * @param {DisplayPrefs} display
 * @param {PanelActions} act
 * @returns {HTMLElement}
 */
function displaySection(doc, display, act) {
  const section = doc.createElement("div");
  section.className = "picker-display";
  const heading = doc.createElement("h3");
  heading.className = "picker-section-title";
  heading.textContent = DISPLAY_TITLE;
  section.append(heading);
  DISPLAY_OPTIONS.forEach(([key, label], index) => {
    const toggle = button(doc, "picker-toggle", label, () =>
      act.toggle(key, index),
    );
    toggle.setAttribute("aria-pressed", String(display[key]));
    section.append(toggle);
  });
  return section;
}

/**
 * The panel: its title, the layouts, the current layout's cells, an open
 * cell's list of views, Display options, and Copy link.
 * @param {Document} doc
 * @param {string[]} cells  the setup shown
 * @param {number | null} opened  the cell whose list is open, if any
 * @param {DisplayPrefs} display  the current display preferences
 * @param {PanelActions} act
 * @param {CopySeams} copy
 * @returns {HTMLElement}
 */
function pickerPanel(doc, cells, opened, display, act, copy) {
  const panel = doc.createElement("section");
  panel.className = "picker";
  panel.setAttribute("aria-label", TITLE);
  const title = doc.createElement("h2");
  title.className = "picker-title";
  title.textContent = TITLE;
  panel.append(
    title,
    layoutButtons(doc, shapeOf(cells), act),
    cellButtons(doc, cells, opened, act),
  );
  if (opened !== null) {
    panel.append(viewList(doc, cells, opened, act));
  }
  panel.append(displaySection(doc, display, act), copyLinkControl(doc, copy));
  return panel;
}

/**
 * A control to focus in a rebuilt panel: the `index`th match of `selector`.
 * @typedef {{selector: string, index: number}} Focus
 */

/**
 * The layout button at `index`, in SHAPES order.
 * @param {number} index
 * @returns {Focus}
 */
function layoutFocus(index) {
  return { selector: ".picker-layout", index };
}

/**
 * The cell button at `index`.
 * @param {number} index
 * @returns {Focus}
 */
function cellFocus(index) {
  return { selector: ".picker-cell", index };
}

/**
 * The display toggle button at `index`.
 * @param {number} index
 * @returns {Focus}
 */
function toggleFocus(index) {
  return { selector: ".picker-toggle", index };
}

/**
 * Report each tap on the page to `onTap`, except in the lyrics pane (which
 * tells its own taps apart from drags, lyrics_pane.js) or the time bar
 * (where drag-to-scrub releases must not open the Layout picker).
 * @param {HTMLElement} root
 * @param {() => void} onTap
 */
export function listenTaps(root, onTap) {
  root.addEventListener("click", (event) => {
    const target = /** @type {Element} */ (event.target);
    if (!target.closest(".lyrics-pane, .time-bar")) {
      onTap();
    }
  });
}

/**
 * The setup the page starts on (layouts.js `chooseCells`), with the retired
 * swaps removed, an address's setup kept, and the address rewritten to
 * carry the setup shown.
 * @param {PickerSeams} seams
 * @returns {string[]}
 */
function startingCells(seams) {
  forgetSwaps(seams.storage);
  const { cells, fromAddress } = chooseCells(
    seams.search(),
    readCells(seams.storage),
  );
  if (fromAddress) {
    writeCells(seams.storage, cells);
  }
  seams.replaceSearch(searchWithCells(seams.search(), cells));
  return cells;
}

/**
 * Start the picker: the setup chosen, and the button in `seams.parent`. The
 * page calls `tap` for each tap, `setIdle` with each shown step, and draws
 * `cells()`.
 * @param {Document} doc
 * @param {PickerSeams} seams
 */
export function startPicker(doc, seams) {
  let cells = startingCells(seams);
  let display = readDisplayPrefs(seams.storage);
  /** @type {CopySeams} */
  const copy = {
    address: seams.address,
    copy: seams.copy,
    after: seams.host.after,
  };
  /** @type {HTMLElement | null} */
  let panel = null;
  /** @type {number | null} */
  let opened = null;
  let idle = false;

  const close = () => {
    panel?.remove();
    panel = null;
    opened = null;
  };
  /**
   * Rebuild the panel; `focus`, when given, names the control to focus in
   * the new one, since removing the old panel drops focus to the body.
   * @param {Focus} [focus]
   */
  const draw = (focus) => {
    panel?.remove();
    panel = pickerPanel(doc, cells, opened, display, act, copy);
    seams.parent.append(panel);
    if (focus) {
      const controls = /** @type {NodeListOf<HTMLElement>} */ (
        panel.querySelectorAll(focus.selector)
      );
      controls[focus.index]?.focus();
    }
  };
  const open = () => {
    close();
    draw();
  };
  /**
   * @param {string[]} next
   * @param {Focus} focus  the control the action came from, or its cell
   */
  const change = (next, focus) => {
    cells = next;
    opened = null;
    // Kept for this page even when the storage refuses it.
    writeCells(seams.storage, cells);
    seams.replaceSearch(searchWithCells(seams.search(), cells));
    draw(focus);
    seams.redraw();
  };
  /** @type {PanelActions} */
  const act = {
    layout: (shape) => {
      const count = SHAPES.indexOf(shape) + 1;
      change(withCount(cells, count), layoutFocus(count - 1));
    },
    cell: (index) => {
      opened = opened === index ? null : index;
      draw(cellFocus(index));
    },
    // The view's button goes with its list, so focus goes to its cell.
    view: (index, view) =>
      change(
        cells.map((v, i) => (i === index ? view : v)),
        cellFocus(index),
      ),
    toggle: (key, index) => {
      display = { ...display, [key]: !display[key] };
      // Kept for this page even when the storage refuses it.
      writeDisplayPrefs(seams.storage, display);
      draw(toggleFocus(index));
      seams.redraw();
    },
  };
  const shown = pickerButton(doc, seams.host, open);
  seams.parent.append(shown.node);

  return {
    /** A tap on the page: closes an open panel, else shows the button. */
    tap: () => (panel ? close() : shown.show()),
    /**
     * The step into idle (the cover wall) hides the button, cancels its
     * wait, and closes the panel; a panel opened on the wall stays.
     * @param {boolean} isIdle
     */
    setIdle: (isIdle) => {
      if (isIdle && !idle) {
        shown.hide();
        close();
      }
      idle = isIdle;
    },
    /** @returns {string[]} the setup to draw */
    cells: () => cells,
    /** @returns {DisplayPrefs} the display preferences to draw with */
    display: () => ({ ...display }),
  };
}
