// Picker Media filter segmented control: renders Both / Music / Podcasts,
// persists to DISPLAY_KEY, keeps focus on the clicked segment, and redraws.
import assert from "node:assert/strict";
import test from "node:test";

import {
  fakeHost,
  makeRoot,
  memoryStorage,
  text,
} from "./live_test_helpers.mjs";
import { startPicker } from "./picker.js";
import { DEFAULT_DISPLAY_PREFS, DISPLAY_KEY } from "./setup_store.js";

const PAGE = "http://192.0.2.10:8710/live/";

function setupPicker({ storage = memoryStorage() } = {}) {
  const { dom } = makeRoot();
  const doc = dom.window.document;
  const host = fakeHost();
  const seams = {
    parent: doc.body,
    host,
    storage,
    query: "",
    redraws: 0,
    search: () => seams.query,
    replaceSearch: (next) => {
      seams.query = next;
    },
    redraw: () => {
      seams.redraws += 1;
    },
    address: () => `${PAGE}${seams.query}`,
    copy: async () => {},
  };
  const started = startPicker(doc, seams);
  started.tap();
  doc.querySelector(".picker-button").click();
  return { doc, seams, storage, started };
}

test("picker renders Media segmented control with Both active by default", () => {
  const { doc } = setupPicker();
  const section = doc.querySelector(".picker .picker-media");
  assert.notEqual(section, null);
  assert.equal(text(section.querySelector(".picker-section-title")), "Media");
  const group = section.querySelector(".picker-segmented");
  assert.equal(group.getAttribute("role"), "group");
  assert.equal(group.getAttribute("aria-label"), "Media");
  const segments = [...section.querySelectorAll(".picker-segment")];
  assert.deepEqual(segments.map(text), ["Both", "Music", "Podcasts"]);
  assert.deepEqual(
    segments.map((b) => b.getAttribute("aria-pressed")),
    ["true", "false", "false"],
  );
  assert.equal(doc.querySelector("[style]"), null);
});

test("clicking a Media segment updates mediaFilter, stores, focuses, and redraws", () => {
  const { doc, seams, storage, started } = setupPicker();
  const pick = (index, expected, pressed, redraws) => {
    const segments = [...doc.querySelectorAll(".picker .picker-segment")];
    segments[index].click();
    assert.equal(started.display().mediaFilter, expected);
    assert.equal(
      JSON.parse(storage.items.get(DISPLAY_KEY)).mediaFilter,
      expected,
    );
    assert.equal(seams.redraws, redraws);
    const updated = [...doc.querySelectorAll(".picker .picker-segment")];
    assert.equal(doc.activeElement, updated[index]);
    assert.deepEqual(
      updated.map((b) => b.getAttribute("aria-pressed")),
      pressed,
    );
  };

  pick(1, "music", ["false", "true", "false"], 1);
  pick(2, "podcasts", ["false", "false", "true"], 2);
  pick(0, "both", ["true", "false", "false"], 3);
  assert.deepEqual(started.display(), DEFAULT_DISPLAY_PREFS);
});
