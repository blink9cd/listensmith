// Unit tests for extension/src/config.js.
import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULT_CONFIG,
  isValidDevice,
  isValidDeviceType,
  isValidPort,
  isValidToken,
  normalizeConfig,
  relayBaseUrl,
  storeBaseUrl,
} from "../extension/src/config.js";

const VALID_TOKEN = "a".repeat(64);
const MIXED_HEX_TOKEN =
  "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

test("DEFAULT_CONFIG exposes expected defaults and is frozen", () => {
  assert.deepEqual(DEFAULT_CONFIG, {
    storePort: 47831,
    relayPort: 47832,
    enabled: true,
    token: "",
    device: "",
    deviceType: "",
  });
  assert.equal(Object.isFrozen(DEFAULT_CONFIG), true);
});

test("isValidToken accepts 64 lowercase hex characters and rejects others", () => {
  assert.equal(isValidToken(VALID_TOKEN), true);
  assert.equal(isValidToken(MIXED_HEX_TOKEN), true);

  for (const bad of [
    "",
    "a".repeat(63),
    "a".repeat(65),
    "A".repeat(64),
    "g".repeat(64),
    `${VALID_TOKEN} `,
    null,
    undefined,
    12345,
  ]) {
    assert.equal(isValidToken(bad), false, `expected invalid: ${String(bad)}`);
  }
});

test("isValidPort accepts integer ports in 1..65535 and rejects others", () => {
  assert.equal(isValidPort(1), true);
  assert.equal(isValidPort(47831), true);
  assert.equal(isValidPort(65535), true);

  for (const bad of [0, -1, 65536, 1.5, NaN, Infinity, "47831", null]) {
    assert.equal(isValidPort(bad), false, `expected invalid: ${String(bad)}`);
  }
});

test("isValidDevice accepts trimmed 1..64 char single-line strings and rejects others", () => {
  assert.equal(isValidDevice("A"), true);
  assert.equal(isValidDevice("Home Desktop"), true);
  assert.equal(isValidDevice("x".repeat(64)), true);

  for (const bad of [
    "",
    "   ",
    " leading",
    "trailing ",
    "x".repeat(65),
    "line1\nline2",
    "line1\rline2",
    null,
    undefined,
    42,
  ]) {
    assert.equal(isValidDevice(bad), false, `expected invalid: ${String(bad)}`);
  }
});

test("isValidDeviceType accepts the five controlled values and rejects others", () => {
  for (const valid of ["desktop", "laptop", "phone", "tablet", "other"]) {
    assert.equal(isValidDeviceType(valid), true, `expected valid: ${valid}`);
  }

  for (const bad of ["", "Desktop", "smartwatch", " laptop ", null, 123]) {
    assert.equal(
      isValidDeviceType(bad),
      false,
      `expected invalid: ${String(bad)}`,
    );
  }
});

test("normalizeConfig returns defaults for missing or invalid inputs", () => {
  for (const bad of [null, undefined, "bad", 42, []]) {
    const normalized = normalizeConfig(bad);
    assert.deepEqual(normalized, DEFAULT_CONFIG);
    assert.notEqual(normalized, DEFAULT_CONFIG);
  }
});

test("normalizeConfig keeps valid values and falls back per field", () => {
  assert.deepEqual(
    normalizeConfig({
      token: `  ${MIXED_HEX_TOKEN}  `,
      storePort: 50001,
      relayPort: 50002,
      enabled: false,
      device: "  Work Laptop  ",
      deviceType: " laptop ",
    }),
    {
      token: MIXED_HEX_TOKEN,
      storePort: 50001,
      relayPort: 50002,
      enabled: false,
      device: "Work Laptop",
      deviceType: "laptop",
    },
  );

  assert.deepEqual(
    normalizeConfig({
      token: "not-hex",
      storePort: 0,
      relayPort: 70000,
      enabled: "yes",
      device: "x".repeat(65),
      deviceType: "smartwatch",
    }),
    DEFAULT_CONFIG,
  );

  assert.deepEqual(
    normalizeConfig({
      device: "   ",
      deviceType: 123,
    }),
    DEFAULT_CONFIG,
  );
});

test("storeBaseUrl and relayBaseUrl build loopback URLs", () => {
  const cfg = normalizeConfig({ storePort: 47831, relayPort: 47832 });
  assert.equal(storeBaseUrl(cfg), "http://127.0.0.1:47831");
  assert.equal(relayBaseUrl(cfg), "http://127.0.0.1:47832");
});
