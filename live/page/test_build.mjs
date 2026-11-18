// The build watcher: the first build id is the page's own, and a different
// one reloads the page once.
import assert from "node:assert/strict";
import test from "node:test";

import { buildWatcher } from "./build.js";

/** A watcher and the count of reloads it asked for. */
function watched() {
  const reloads = { count: 0 };
  const see = buildWatcher(() => {
    reloads.count += 1;
  });
  return { see, reloads };
}

test("the first id is the page's own and reloads nothing", () => {
  const { see, reloads } = watched();
  see("a1b2c3d4e5f60718");
  assert.equal(reloads.count, 0);
});

test("the same id again, as after a restart with unchanged files, reloads nothing", () => {
  const { see, reloads } = watched();
  see("a1b2c3d4e5f60718");
  see("a1b2c3d4e5f60718");
  assert.equal(reloads.count, 0);
});

test("a different id reloads once, and nothing after does again", () => {
  const { see, reloads } = watched();
  see("a1b2c3d4e5f60718");
  see("0000000000000001");
  see("0000000000000001");
  see("0000000000000002");
  see("a1b2c3d4e5f60718");
  assert.equal(reloads.count, 1);
});

test("an id that is not a non-empty string is ignored, first or later", () => {
  const { see, reloads } = watched();
  for (const odd of [undefined, null, "", 7, {}]) {
    see(odd);
  }
  see("a1b2c3d4e5f60718");
  for (const odd of [undefined, null, "", 7, {}]) {
    see(odd);
  }
  assert.equal(reloads.count, 0);
  see("0000000000000001");
  assert.equal(reloads.count, 1);
});

test("each repeat of the page's own id is a reconnect, told to `reconnected`", () => {
  const seen = { reloads: 0, reconnects: 0 };
  const see = buildWatcher(
    () => {
      seen.reloads += 1;
    },
    () => {
      seen.reconnects += 1;
    },
  );
  see("a1b2c3d4e5f60718");
  assert.equal(seen.reconnects, 0);
  see("a1b2c3d4e5f60718");
  see("a1b2c3d4e5f60718");
  assert.deepEqual(seen, { reloads: 0, reconnects: 2 });
  // A different id reloads instead, and a page about to reload hears no more.
  see("0000000000000001");
  see("a1b2c3d4e5f60718");
  assert.deepEqual(seen, { reloads: 1, reconnects: 2 });
});
