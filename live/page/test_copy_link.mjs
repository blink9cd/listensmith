// The picker's Copy link: the page's full address copied,
// `Copied` said for a moment; where the clipboard is refused (an address
// that is not a secure context has none), the address shown selected in a
// read-only field to copy by hand.
import assert from "node:assert/strict";
import test from "node:test";

import { COPIED_MS, copyLinkControl } from "./copy_link.js";
import { fakeHost, makeRoot, text } from "./live_test_helpers.mjs";

const ADDRESS = "http://192.0.2.10:8710/live/?cells=cover,lyrics,album";

/** Let a settled clipboard promise's handlers run. */
function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

/** The control in a fresh document's body, its clipboard `copy`. */
function control(copy) {
  const { dom } = makeRoot();
  const doc = dom.window.document;
  const host = fakeHost();
  const copied = [];
  const node = copyLinkControl(doc, {
    address: () => ADDRESS,
    copy: (address) => {
      copied.push(address);
      return copy(address);
    },
    after: host.after,
  });
  doc.body.append(node);
  return { doc, host, node, copied, button: node.querySelector("button") };
}

test("a Copy link button, with no field until one is needed", () => {
  const { node, button } = control(async () => {});
  assert.equal(node.className, "picker-copy");
  assert.equal(button.className, "picker-copy-button");
  assert.equal(button.type, "button");
  assert.equal(text(button), "Copy link");
  assert.equal(node.querySelector("input"), null);
  assert.equal(node.querySelector("[style]"), null);
});

test("a copy takes the full address and says Copied for a moment", async () => {
  const { host, button, copied, node } = control(async () => {});
  button.click();
  await flush();
  assert.deepEqual(copied, [ADDRESS]);
  assert.equal(text(button), "Copied");
  host.advance(COPIED_MS - 1);
  assert.equal(text(button), "Copied");
  host.advance(1);
  assert.equal(text(button), "Copy link");
  assert.equal(node.querySelector("input"), null);
});

test("a second copy restarts the moment, never adds a timer", async () => {
  const { host, button } = control(async () => {});
  button.click();
  await flush();
  host.advance(COPIED_MS - 10);
  button.click();
  await flush();
  assert.equal(host.pending(), 1);
  host.advance(10);
  assert.equal(text(button), "Copied");
});

/** Assert the control shows `ADDRESS` selected in a read-only field. */
function assertShown(doc, node, button) {
  const field = node.querySelector("input.picker-address");
  assert.ok(field);
  assert.equal(field.readOnly, true);
  assert.equal(field.value, ADDRESS);
  assert.equal(field.getAttribute("aria-label"), "Page address");
  assert.equal(doc.activeElement, field);
  assert.equal(field.selectionStart, 0);
  assert.equal(field.selectionEnd, ADDRESS.length);
  assert.equal(text(button), "Copy link");
  return field;
}

test("a refused copy shows the address, selected, in a read-only field", async () => {
  const { doc, node, button } = control(async () => {
    throw new Error("NotAllowedError");
  });
  button.click();
  await flush();
  const field = assertShown(doc, node, button);
  // Refused again, the same field is selected again.
  doc.body.focus();
  button.click();
  await flush();
  assert.equal(assertShown(doc, node, button), field);
  assert.equal(node.querySelectorAll("input").length, 1);
});

test("no clipboard at all (it throws at once) shows the field too", async () => {
  const { doc, node, button } = control(() => {
    throw new TypeError("navigator.clipboard is undefined");
  });
  button.click();
  await flush();
  assertShown(doc, node, button);
});
