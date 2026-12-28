// Unit tests for extension/src/records.js.
import assert from "node:assert/strict";
import test from "node:test";

import { buildPlayingNow, buildSingle } from "../extension/src/records.js";

const PLAY_ID = "11111111-2222-4333-8444-555555555555";
const META = { version: "0.1.0", mediaPlayer: "Chrome" };

function samplePlay(overrides = {}) {
  return {
    ls_play_id: PLAY_ID,
    ls_piece: 1,
    title: "Time",
    artist: "Pink Floyd",
    album: "The Dark Side of the Moon",
    videoId: "JwYX52BP2Sk",
    artworkUrl: "https://lh3.googleusercontent.com/cover=w544-h544-l90-rj",
    duration: 413.8,
    startedAt: 1700000000.9,
    heardSeconds: 205.7,
    lastPosition: 205.7,
    lastReadAt: 1700000205.7,
    pausedAt: null,
    ...overrides,
  };
}

test("buildSingle emits catalog fields, floored ints, and optional metadata when videoId is present", () => {
  const record = buildSingle(samplePlay({ ls_piece: 2 }), META);

  assert.deepEqual(record, {
    listen_type: "single",
    payload: [
      {
        listened_at: 1700000000,
        track_metadata: {
          artist_name: "Pink Floyd",
          track_name: "Time",
          release_name: "The Dark Side of the Moon",
          additional_info: {
            submission_client: "listensmith-ytm-chrome",
            submission_client_version: "0.1.0",
            media_player: "Chrome",
            music_service: "music.youtube.com",
            music_service_name: "YouTube Music",
            ls_media_type: "music",
            ls_play_id: PLAY_ID,
            ls_piece: 2,
            duration_played: 205,
            duration: 413,
            origin_url: "https://music.youtube.com/watch?v=JwYX52BP2Sk",
            ls_source: "catalog",
            ls_catalog_provider: "youtube_music",
            ls_catalog_id: "JwYX52BP2Sk",
            ls_artwork_url:
              "https://lh3.googleusercontent.com/cover=w544-h544-l90-rj",
          },
        },
      },
    ],
  });
});

test("buildSingle omits catalog fields, origin_url, release_name, duration, and artwork when absent or oversized", () => {
  const oversizedArt = `https://example.invalid/${"a".repeat(2040)}`;
  const record = buildSingle(
    samplePlay({
      videoId: null,
      album: null,
      duration: null,
      artworkUrl: oversizedArt,
      ls_play_id: PLAY_ID.toUpperCase(),
    }),
    { version: "0.2.0", mediaPlayer: "Chromium" },
  );

  const item = record.payload[0];
  const info = item.track_metadata.additional_info;

  assert.equal("release_name" in item.track_metadata, false);
  assert.equal("ls_source" in info, false);
  assert.equal("ls_catalog_provider" in info, false);
  assert.equal("ls_catalog_id" in info, false);
  assert.equal("origin_url" in info, false);
  assert.equal("duration" in info, false);
  assert.equal("ls_artwork_url" in info, false);
  assert.equal(info.ls_play_id, PLAY_ID);
  assert.equal(info.media_player, "Chromium");
});

test("buildSingle omits ls_artwork_url when artworkUrl is null, short, non-https, or has whitespace", () => {
  for (const badArtwork of [
    null,
    "https://a",
    "http://example.invalid/cover.jpg",
    "https://example.invalid/cover art.jpg",
  ]) {
    const record = buildSingle(samplePlay({ artworkUrl: badArtwork }), META);
    const info = record.payload[0].track_metadata.additional_info;
    assert.equal("ls_artwork_url" in info, false, String(badArtwork));
  }
});

test("buildPlayingNow emits live state fields with catalog metadata when videoId is present", () => {
  const action = {
    kind: "playing_now",
    play: samplePlay(),
    state: "playing",
    position: 42.5,
    measuredAt: 1700000042.5,
  };

  const record = buildPlayingNow(action, META);

  assert.deepEqual(record, {
    listen_type: "playing_now",
    payload: [
      {
        track_metadata: {
          artist_name: "Pink Floyd",
          track_name: "Time",
          release_name: "The Dark Side of the Moon",
          additional_info: {
            submission_client: "listensmith-ytm-chrome",
            submission_client_version: "0.1.0",
            media_player: "Chrome",
            music_service: "music.youtube.com",
            music_service_name: "YouTube Music",
            ls_media_type: "music",
            ls_play_id: PLAY_ID,
            ls_state: "playing",
            ls_position_seconds: 42.5,
            ls_measured_at: 1700000042.5,
            duration: 413,
            origin_url: "https://music.youtube.com/watch?v=JwYX52BP2Sk",
            ls_source: "catalog",
            ls_catalog_provider: "youtube_music",
            ls_catalog_id: "JwYX52BP2Sk",
            ls_artwork_url:
              "https://lh3.googleusercontent.com/cover=w544-h544-l90-rj",
          },
        },
      },
    ],
  });
});

test("buildPlayingNow omits catalog fields and optional metadata when videoId is null", () => {
  const action = {
    kind: "playing_now",
    play: samplePlay({
      videoId: null,
      album: "",
      duration: null,
      artworkUrl: null,
    }),
    state: "paused",
    position: -5,
    measuredAt: 1700000050,
  };

  const record = buildPlayingNow(action, META);
  const item = record.payload[0];
  const info = item.track_metadata.additional_info;

  assert.equal("listened_at" in item, false);
  assert.equal("release_name" in item.track_metadata, false);
  assert.equal("ls_source" in info, false);
  assert.equal("ls_catalog_provider" in info, false);
  assert.equal("ls_catalog_id" in info, false);
  assert.equal("origin_url" in info, false);
  assert.equal("ls_piece" in info, false);
  assert.equal(info.ls_state, "paused");
  assert.equal(info.ls_position_seconds, 0);
  assert.equal(info.ls_measured_at, 1700000050);
  assert.equal("ls_device" in info, false);
  assert.equal("ls_device_type" in info, false);
});

test("buildSingle and buildPlayingNow emit ls_device and ls_device_type when valid", () => {
  const metaWithDevice = {
    version: "0.1.0",
    mediaPlayer: "Chrome",
    device: "  Work Laptop  ",
    deviceType: " laptop ",
  };

  const single = buildSingle(samplePlay(), metaWithDevice);
  const singleInfo = single.payload[0].track_metadata.additional_info;
  assert.equal(singleInfo.ls_device, "Work Laptop");
  assert.equal(singleInfo.ls_device_type, "laptop");

  const now = buildPlayingNow(
    {
      kind: "playing_now",
      play: samplePlay(),
      state: "playing",
      position: 12.0,
      measuredAt: 1700000012.0,
    },
    metaWithDevice,
  );
  const nowInfo = now.payload[0].track_metadata.additional_info;
  assert.equal(nowInfo.ls_device, "Work Laptop");
  assert.equal(nowInfo.ls_device_type, "laptop");
});

test("buildSingle omits ls_device and ls_device_type when empty, oversized, or invalid", () => {
  for (const badMeta of [
    { ...META, device: "", deviceType: "" },
    { ...META, device: "   ", deviceType: "smartwatch" },
    { ...META, device: "a".repeat(65), deviceType: "Desktop" },
    { ...META, device: "bad\nlabel", deviceType: "" },
  ]) {
    const record = buildSingle(samplePlay(), badMeta);
    const info = record.payload[0].track_metadata.additional_info;
    assert.equal("ls_device" in info, false);
    assert.equal("ls_device_type" in info, false);
  }
});
