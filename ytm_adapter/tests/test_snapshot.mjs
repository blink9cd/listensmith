// Unit tests for extension/src/snapshot.js.
import assert from "node:assert/strict";
import test from "node:test";

import {
  extractVideoId,
  normalizeSnapshot,
  pickArtworkUrl,
} from "../extension/src/snapshot.js";

test("extractVideoId extracts 11-char ID from pageUrl or falls back to linkHref", () => {
  assert.equal(
    extractVideoId(
      "https://music.youtube.com/watch?v=VidSample01&list=RD",
      null,
    ),
    "VidSample01",
  );
  assert.equal(
    extractVideoId(
      "https://music.youtube.com/playlist?list=PL123",
      "https://music.youtube.com/watch?v=abc_DEF-012",
    ),
    "abc_DEF-012",
  );
  assert.equal(
    extractVideoId("https://music.youtube.com/", "/watch?v=xyz12345678"),
    "xyz12345678",
  );
});

test("extractVideoId rejects non-YTM origins and protocol-relative URLs", () => {
  assert.equal(
    extractVideoId("https://evil.example/watch?v=VidSample01", null),
    null,
  );
  assert.equal(
    extractVideoId("http://music.youtube.com/watch?v=VidSample01", null),
    null,
  );
  assert.equal(
    extractVideoId(
      "https://music.youtube.com.evil.example/watch?v=VidSample01",
      null,
    ),
    null,
  );
  assert.equal(
    extractVideoId(null, "//evil.example/watch?v=VidSample01"),
    null,
  );
});

test("extractVideoId returns null when neither source has a valid 11-char ID", () => {
  assert.equal(
    extractVideoId("https://music.youtube.com/watch?v=short", "not a url"),
    null,
  );
  assert.equal(
    extractVideoId("https://music.youtube.com/watch?v=toolong12345", ""),
    null,
  );
  assert.equal(
    extractVideoId("https://music.youtube.com/watch?v=bad!char123", null),
    null,
  );
  assert.equal(extractVideoId(null, undefined), null);
  assert.equal(extractVideoId("http://[::1", "http://[::1"), null);
});

test("pickArtworkUrl selects largest https artwork by WxH area", () => {
  const artwork = [
    { src: "https://example.com/small.jpg", sizes: "120x120" },
    { src: "https://example.com/large.jpg", sizes: "544x544" },
    { src: "https://example.com/medium.jpg", sizes: "226x226" },
  ];
  assert.equal(pickArtworkUrl(artwork), "https://example.com/large.jpg");
});

test("pickArtworkUrl handles multi-size strings, missing sizes, and tie-breaking", () => {
  const artwork = [
    { src: "https://example.com/multi.jpg", sizes: "64x64 512x512" },
    { src: "https://example.com/tie.jpg", sizes: "512x512" },
  ];
  assert.equal(pickArtworkUrl(artwork), "https://example.com/multi.jpg");

  assert.equal(
    pickArtworkUrl([
      { src: "https://example.com/unsized.jpg" },
      { src: "https://example.com/bad-size.jpg", sizes: "large" },
    ]),
    "https://example.com/unsized.jpg",
  );
});

test("pickArtworkUrl ignores non-https, malformed, short, whitespace, oversized, and invalid entries", () => {
  const tooLong = `https://example.com/${"a".repeat(2040)}`;
  const artwork = [
    null,
    "not-an-object",
    { src: 123, sizes: "1000x1000" },
    { src: "http://example.com/insecure.jpg", sizes: "1000x1000" },
    { src: "data:image/png;base64,AAAA", sizes: "1000x1000" },
    { src: "not-a-valid-url", sizes: "1000x1000" },
    { src: "https://a", sizes: "1000x1000" },
    { src: "https://example.com/cover art.jpg", sizes: "1000x1000" },
    { src: "https://[::1", sizes: "1000x1000" },
    { src: tooLong, sizes: "1000x1000" },
    { src: "https://example.com/ok.jpg", sizes: "64x64" },
  ];
  assert.equal(pickArtworkUrl(artwork), "https://example.com/ok.jpg");
  assert.equal(pickArtworkUrl(null), null);
  assert.equal(pickArtworkUrl([]), null);
  assert.equal(
    pickArtworkUrl([
      { src: "http://example.com/only-http.jpg", sizes: "64x64" },
    ]),
    null,
  );
});

test("normalizeSnapshot returns ad marker when raw.isAd is true", () => {
  assert.deepEqual(
    normalizeSnapshot({
      isAd: true,
      tabId: 7,
      now: 1700000000.5,
      title: "Ad Title",
      artist: "Ad Sponsor",
    }),
    { isAd: true, tabId: 7, now: 1700000000.5 },
  );
});

test("normalizeSnapshot returns null for malformed snapshots or blank title/artist", () => {
  for (const bad of [
    null,
    [],
    { tabId: "7", now: 100, state: "playing", title: "T", artist: "A" },
    { tabId: 7, now: NaN, state: "playing", title: "T", artist: "A" },
    { tabId: 7, now: 100, state: "unknown", title: "T", artist: "A" },
    { tabId: 7, now: 100, state: "playing", title: "   ", artist: "A" },
    { tabId: 7, now: 100, state: "playing", title: "T", artist: "" },
    { tabId: 7, now: 100, state: "playing", title: null, artist: "A" },
    { tabId: 7, now: 100, state: "playing", title: "T", artist: 42 },
  ]) {
    assert.equal(normalizeSnapshot(bad), null, JSON.stringify(bad));
  }
});

test("normalizeSnapshot trims fields and normalizes finite position, duration, and playbackRate", () => {
  assert.deepEqual(
    normalizeSnapshot({
      isAd: false,
      tabId: 3,
      now: 1700000100,
      state: "playing",
      title: "  Harbor Lights  ",
      artist: "  The Paper Lanterns  ",
      album: "  Noon Tides  ",
      pageUrl: "https://music.youtube.com/watch?v=VidSample01",
      linkHref: null,
      artwork: [{ src: "https://example.com/art.jpg", sizes: "544x544" }],
      position: 42.5,
      duration: 213.4,
      playbackRate: 1.5,
    }),
    {
      isAd: false,
      tabId: 3,
      now: 1700000100,
      state: "playing",
      title: "Harbor Lights",
      artist: "The Paper Lanterns",
      album: "Noon Tides",
      videoId: "VidSample01",
      artworkUrl: "https://example.com/art.jpg",
      position: 42.5,
      duration: 213.4,
      playbackRate: 1.5,
    },
  );
});

test("normalizeSnapshot normalizes missing album, negative position, non-positive duration, and playbackRate bounds", () => {
  assert.deepEqual(
    normalizeSnapshot({
      tabId: 4,
      now: 1700000200,
      state: "paused",
      title: "Track",
      artist: "Artist",
      album: "   ",
      pageUrl: "https://music.youtube.com/",
      linkHref: null,
      artwork: [],
      position: -5,
      duration: 0,
      playbackRate: 0,
    }),
    {
      isAd: false,
      tabId: 4,
      now: 1700000200,
      state: "paused",
      title: "Track",
      artist: "Artist",
      album: null,
      videoId: null,
      artworkUrl: null,
      position: 0,
      duration: null,
      playbackRate: 1.0,
    },
  );

  const clamped = normalizeSnapshot({
    tabId: 4,
    now: 1700000201,
    state: "playing",
    title: "Track",
    artist: "Artist",
    playbackRate: 32,
  });
  assert.equal(clamped?.playbackRate, 16);
});
