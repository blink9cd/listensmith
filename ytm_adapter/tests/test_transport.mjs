// Unit tests for extension/src/transport.js.
import assert from "node:assert/strict";
import test from "node:test";

import { SUBMISSION_CLIENT } from "../extension/src/records.js";
import {
  DEFAULT_RELAY_TIMEOUT_MS,
  DEFAULT_STORE_TIMEOUT_MS,
  MAX_RESPONSE_BODY_BYTES,
  createNowPlayingSender,
  postListen,
  probeRelay,
  validateToken,
} from "../extension/src/transport.js";

const TOKEN = "a".repeat(64);
const STORE_URL = "http://127.0.0.1:47831";
const RELAY_URL = "http://127.0.0.1:47832";

function fakeResponse(status, body = "") {
  return {
    status,
    async text() {
      return body;
    },
  };
}

test("default timeout constants match contract", () => {
  assert.equal(DEFAULT_STORE_TIMEOUT_MS, 5000);
  assert.equal(DEFAULT_RELAY_TIMEOUT_MS, 2000);
});

test("postListen sends Authorization Token and JSON Content-Type and handles 200", async () => {
  let capturedUrl = "";
  let capturedInit = null;
  const fetchImpl = async (url, init) => {
    capturedUrl = url;
    capturedInit = init;
    return fakeResponse(200, JSON.stringify({ status: "ok" }));
  };

  const payload = { listen_type: "single", payload: [] };
  const result = await postListen(`${STORE_URL}/`, TOKEN, payload, {
    fetchImpl,
    timeoutMs: 1500,
  });

  assert.equal(capturedUrl, `${STORE_URL}/1/submit-listens`);
  assert.equal(capturedInit.method, "POST");
  assert.deepEqual(capturedInit.headers, {
    Authorization: `Token ${TOKEN}`,
    "Content-Type": "application/json",
  });
  assert.equal(capturedInit.body, JSON.stringify(payload));
  assert.equal(capturedInit.redirect, "error");
  assert.ok(capturedInit.signal instanceof AbortSignal);
  assert.deepEqual(result, {
    ok: true,
    status: 200,
    terminal: false,
    message: "ok",
  });
});

test("postListen classifies 400 and 413 as terminal and extracts error/message/text/fallback", async () => {
  const r400 = await postListen(
    STORE_URL,
    TOKEN,
    {},
    {
      fetchImpl: async () =>
        fakeResponse(400, JSON.stringify({ error: "invalid record" })),
    },
  );
  assert.deepEqual(r400, {
    ok: false,
    status: 400,
    terminal: true,
    message: "invalid record",
  });

  const r413 = await postListen(
    STORE_URL,
    TOKEN,
    {},
    {
      fetchImpl: async () =>
        fakeResponse(413, JSON.stringify({ message: "too large" })),
    },
  );
  assert.deepEqual(r413, {
    ok: false,
    status: 413,
    terminal: true,
    message: "too large",
  });

  const r401 = await postListen(
    STORE_URL,
    TOKEN,
    {},
    {
      fetchImpl: async () => fakeResponse(401, "unauthorized plain text"),
    },
  );
  assert.deepEqual(r401, {
    ok: false,
    status: 401,
    terminal: false,
    message: "unauthorized plain text",
  });

  const r503 = await postListen(
    STORE_URL,
    TOKEN,
    {},
    {
      fetchImpl: async () => fakeResponse(503, ""),
    },
  );
  assert.deepEqual(r503, {
    ok: false,
    status: 503,
    terminal: false,
    message: "HTTP 503",
  });

  const r500 = await postListen(
    STORE_URL,
    TOKEN,
    {},
    {
      fetchImpl: async () => fakeResponse(500, JSON.stringify(["not-object"])),
    },
  );
  assert.equal(r500.ok, false);
  assert.equal(r500.terminal, false);
  assert.equal(r500.message, '["not-object"]');
});

test("postListen converts network errors (Error and non-Error) into transient status 0", async () => {
  const errResult = await postListen(
    STORE_URL,
    TOKEN,
    {},
    {
      fetchImpl: async () => {
        throw new Error("ECONNREFUSED");
      },
    },
  );
  assert.deepEqual(errResult, {
    ok: false,
    status: 0,
    terminal: false,
    message: "ECONNREFUSED",
  });

  const strResult = await postListen(
    STORE_URL,
    TOKEN,
    {},
    {
      fetchImpl: async () => {
        throw "timeout";
      },
    },
  );
  assert.deepEqual(strResult, {
    ok: false,
    status: 0,
    terminal: false,
    message: "timeout",
  });
});

test("createNowPlayingSender keeps at most 1 in-flight and 1 waiting slot, overwrites waiting, and drops errors", async () => {
  /** @type {Array<{ body: string, resolve: (r: unknown) => void, reject: (e: unknown) => void }>} */
  const inFlightCalls = [];
  const fetchImpl = (_url, init) =>
    new Promise((resolve, reject) => {
      inFlightCalls.push({ body: init.body, resolve, reject });
    });

  const sender = createNowPlayingSender({ fetchImpl, timeoutMs: 1000 });

  const p1 = sender.send(RELAY_URL, TOKEN, { seq: 1 });
  assert.equal(inFlightCalls.length, 1);

  // While seq 1 is in flight, seq 2 enters waiting, then seq 3 overwrites seq 2.
  const p2 = sender.send(RELAY_URL, TOKEN, { seq: 2 });
  const p3 = sender.send(RELAY_URL, TOKEN, { seq: 3 });
  assert.equal(inFlightCalls.length, 1);

  // Even if seq 1 fails with a network error, the sender drops the error and sends seq 3.
  inFlightCalls[0].reject(new Error("relay down"));
  await Promise.resolve();
  await Promise.resolve();

  assert.equal(inFlightCalls.length, 2);
  assert.equal(inFlightCalls[1].body, JSON.stringify({ seq: 3 }));

  inFlightCalls[1].resolve(fakeResponse(200, "ok"));
  await Promise.all([p1, p2, p3]);

  // After draining, a subsequent send starts a fresh in-flight request.
  const p4 = sender.send(RELAY_URL, TOKEN, { seq: 4 });
  assert.equal(inFlightCalls.length, 3);
  inFlightCalls[2].resolve(fakeResponse(200, "ok"));
  await p4;
});

test("validateToken calls GET /1/validate-token with Authorization header", async () => {
  let capturedUrl = "";
  let capturedInit = null;
  const validRes = await validateToken(STORE_URL, TOKEN, {
    fetchImpl: async (url, init) => {
      capturedUrl = url;
      capturedInit = init;
      return fakeResponse(
        200,
        JSON.stringify({ code: 200, message: "Token valid.", valid: true }),
      );
    },
  });

  assert.equal(capturedUrl, `${STORE_URL}/1/validate-token`);
  assert.equal(capturedInit.method, "GET");
  assert.equal(capturedInit.redirect, "error");
  assert.deepEqual(capturedInit.headers, {
    Authorization: `Token ${TOKEN}`,
  });
  assert.deepEqual(validRes, {
    ok: true,
    valid: true,
    status: 200,
    message: "Token valid.",
  });

  const invalidRes = await validateToken(STORE_URL, TOKEN, {
    fetchImpl: async () =>
      fakeResponse(
        200,
        JSON.stringify({ code: 200, message: "Token invalid.", valid: false }),
      ),
  });
  assert.deepEqual(invalidRes, {
    ok: true,
    valid: false,
    status: 200,
    message: "Token invalid.",
  });

  const unauthRes = await validateToken(STORE_URL, TOKEN, {
    fetchImpl: async () => fakeResponse(401, "bad token"),
  });
  assert.deepEqual(unauthRes, {
    ok: false,
    valid: false,
    status: 401,
    message: "bad token",
  });

  const errRes = await validateToken(STORE_URL, TOKEN, {
    fetchImpl: async () => {
      throw new Error("offline");
    },
  });
  assert.deepEqual(errRes, {
    ok: false,
    valid: false,
    status: 0,
    message: "offline",
  });
});

test("probeRelay calls GET /now and reports ok, HTTP error, and network error", async () => {
  let capturedUrl = "";
  let capturedInit = null;
  const okRes = await probeRelay(`${RELAY_URL}/`, {
    fetchImpl: async (url, init) => {
      capturedUrl = url;
      capturedInit = init;
      return fakeResponse(200, JSON.stringify({ state: "idle" }));
    },
  });

  assert.equal(capturedUrl, `${RELAY_URL}/now`);
  assert.equal(capturedInit.method, "GET");
  assert.equal(capturedInit.redirect, "error");
  assert.deepEqual(capturedInit.headers, {
    "X-Listensmith-Client": SUBMISSION_CLIENT,
  });
  assert.deepEqual(okRes, { ok: true, status: 200, message: "ok" });

  const errStatus = await probeRelay(RELAY_URL, {
    fetchImpl: async () => fakeResponse(503, "starting"),
  });
  assert.deepEqual(errStatus, { ok: false, status: 503, message: "starting" });

  const errNet = await probeRelay(RELAY_URL, {
    fetchImpl: async () => {
      throw new Error("refused");
    },
  });
  assert.deepEqual(errNet, { ok: false, status: 0, message: "refused" });
});

test("default options fall back to globalThis.fetch and default timeouts", async () => {
  const originalFetch = globalThis.fetch;
  const seenUrls = [];
  globalThis.fetch = async (url) => {
    seenUrls.push(String(url));
    return fakeResponse(200, JSON.stringify({ valid: true }));
  };
  try {
    const postRes = await postListen(STORE_URL, TOKEN, {
      listen_type: "single",
    });
    assert.equal(postRes.ok, true);

    const sender = createNowPlayingSender();
    await sender.send(RELAY_URL, TOKEN, { listen_type: "playing_now" });

    const valRes = await validateToken(STORE_URL, TOKEN);
    assert.equal(valRes.valid, true);

    const probeRes = await probeRelay(RELAY_URL);
    assert.equal(probeRes.ok, true);

    assert.deepEqual(seenUrls, [
      `${STORE_URL}/1/submit-listens`,
      `${RELAY_URL}/1/submit-listens`,
      `${STORE_URL}/1/validate-token`,
      `${RELAY_URL}/now`,
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("stream-reads response bodies with MAX_RESPONSE_BODY_BYTES cap and cancels oversized streams", async () => {
  const encoder = new TextEncoder();

  // Multi-chunk stream within cap.
  const okStream = new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode('{"error":'));
      controller.enqueue(encoder.encode('"chunked error"}'));
      controller.close();
    },
  });
  const chunked = await postListen(
    STORE_URL,
    TOKEN,
    {},
    { fetchImpl: async () => new Response(okStream, { status: 400 }) },
  );
  assert.equal(chunked.message, "chunked error");

  // Oversized stream cancels early and truncates at MAX_RESPONSE_BODY_BYTES.
  let canceled = false;
  const bigStream = new ReadableStream({
    pull(controller) {
      controller.enqueue(encoder.encode("X".repeat(3000)));
    },
    cancel() {
      canceled = true;
      return Promise.reject(new Error("cancel ignored"));
    },
  });
  const oversized = await postListen(
    STORE_URL,
    TOKEN,
    {},
    { fetchImpl: async () => new Response(bigStream, { status: 500 }) },
  );
  assert.equal(canceled, true);
  assert.equal(oversized.message.length, MAX_RESPONSE_BODY_BYTES);

  // Response with no body and no text() falls back cleanly to HTTP status.
  const bare = await postListen(
    STORE_URL,
    TOKEN,
    {},
    { fetchImpl: async () => /** @type {any} */ ({ status: 502, body: null }) },
  );
  assert.equal(bare.message, "HTTP 502");
});
