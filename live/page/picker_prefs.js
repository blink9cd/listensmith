// Picker preference sections: the 3-way Media filter segmented control and the
// per-device Display toggle buttons. Split from picker.js to keep each module
// small and focused.

/** @typedef {import("./setup_store.js").DisplayPrefs} DisplayPrefs */
/** @typedef {import("./setup_store.js").MediaFilter} MediaFilter */
/** @typedef {Exclude<keyof DisplayPrefs, "mediaFilter">} DisplayToggleKey */

const MEDIA_TITLE = "Media";
const DISPLAY_TITLE = "Display";

/**
 * Media filter options, in segmented-control order.
 * @type {ReadonlyArray<readonly [MediaFilter, string]>}
 */
const MEDIA_OPTIONS = Object.freeze([
  ["both", "Both"],
  ["music", "Music"],
  ["podcasts", "Podcasts"],
]);

/**
 * Per-device visual display options, in panel order.
 * @type {ReadonlyArray<readonly [DisplayToggleKey, string]>}
 */
const DISPLAY_OPTIONS = Object.freeze([
  ["adaptiveColor", "Adaptive colors"],
  ["ambientBackdrop", "Ambient backdrop"],
  ["vinylSleeve", "Vinyl sleeve"],
  ["karaokeFill", "Karaoke fill"],
  ["focusLyrics", "Focus lyrics"],
  ["visualStats", "Visual stats"],
]);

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
 * The Media section: a 3-way segmented control (`Both` / `Music` / `Podcasts`).
 * @param {Document} doc
 * @param {MediaFilter} current
 * @param {(filter: MediaFilter, index: number) => void} onSelect
 * @returns {HTMLElement}
 */
export function mediaSection(doc, current, onSelect) {
  const section = doc.createElement("div");
  section.className = "picker-media";
  const heading = doc.createElement("h3");
  heading.className = "picker-section-title";
  heading.textContent = MEDIA_TITLE;
  const group = doc.createElement("div");
  group.className = "picker-segmented";
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", MEDIA_TITLE);
  MEDIA_OPTIONS.forEach(([value, label], index) => {
    const seg = button(doc, "picker-segment", label, () =>
      onSelect(value, index),
    );
    seg.setAttribute("aria-pressed", String(current === value));
    group.append(seg);
  });
  section.append(heading, group);
  return section;
}

/**
 * Per-device display toggles in `DISPLAY_OPTIONS` order.
 * @param {Document} doc
 * @param {DisplayPrefs} display
 * @param {(key: DisplayToggleKey, index: number) => void} onToggle
 * @returns {HTMLElement}
 */
export function displaySection(doc, display, onToggle) {
  const section = doc.createElement("div");
  section.className = "picker-display";
  const heading = doc.createElement("h3");
  heading.className = "picker-section-title";
  heading.textContent = DISPLAY_TITLE;
  section.append(heading);
  DISPLAY_OPTIONS.forEach(([key, label], index) => {
    const toggle = button(doc, "picker-toggle", label, () =>
      onToggle(key, index),
    );
    toggle.setAttribute("aria-pressed", String(display[key]));
    section.append(toggle);
  });
  return section;
}
