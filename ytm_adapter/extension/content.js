// Content script injected on https://music.youtube.com/* to observe <video>
// playback events, MediaSession metadata, and ad state, forwarding raw
// snapshots to the MV3 service worker.

(() => {
  "use strict";

  const POLL_INTERVAL_MS = 2000;
  const VIDEO_EVENTS = [
    "play",
    "pause",
    "seeked",
    "waiting",
    "playing",
    "ended",
    "loadedmetadata",
    "ratechange",
  ];
  const AD_PLAYER_SELECTOR =
    "#movie_player.ad-showing, .html5-video-player.ad-showing";
  const WATCH_LINK_SELECTOR =
    'ytmusic-player-bar a[href*="watch?v="], a.ytp-title-link';

  /**
   * @typedef {object} ContentRuntimeApi
   * @property {string} [id]
   * @property {(message: unknown) => Promise<unknown> | void} sendMessage
   */

  /**
   * Return the Chrome runtime API when available in the content script context.
   * @returns {ContentRuntimeApi | null}
   */
  function getChromeRuntime() {
    const scope = /** @type {{ chrome?: { runtime?: ContentRuntimeApi } }} */ (
      /** @type {unknown} */ (globalThis)
    );
    return scope.chrome?.runtime ?? null;
  }

  /**
   * Return whether the YouTube Music player is currently showing an ad.
   * @returns {boolean}
   */
  function isAdShowing() {
    return document.querySelector(AD_PLAYER_SELECTOR) !== null;
  }

  /**
   * Read the watch link href from the player bar or title overlay when present.
   * @returns {string | null}
   */
  function readWatchLinkHref() {
    for (const link of document.querySelectorAll(WATCH_LINK_SELECTOR)) {
      if (link instanceof HTMLAnchorElement) {
        const href = link.getAttribute("href") ?? link.href;
        if (typeof href === "string" && href.includes("watch?v=")) {
          return href;
        }
      }
    }
    return null;
  }

  /**
   * Map the HTMLVideoElement state to a ListenSmith playback state string.
   * @param {HTMLVideoElement} video
   * @returns {"playing" | "paused" | "buffering" | "stopped"}
   */
  function derivePlaybackState(video) {
    if (video.ended) {
      return "stopped";
    }
    if (video.paused) {
      return "paused";
    }
    if (video.readyState < HTMLMediaElement.HAVE_FUTURE_DATA) {
      return "buffering";
    }
    return "playing";
  }

  /**
   * Read current track metadata and artwork list from navigator.mediaSession.
   * @returns {{
   *   title: string,
   *   artist: string,
   *   album: string | null,
   *   artwork: Array<{ src: string, sizes: string }>,
   * }}
   */
  function readMediaMetadata() {
    const meta = navigator.mediaSession?.metadata ?? null;
    if (meta === null) {
      return { title: "", artist: "", album: null, artwork: [] };
    }
    const artwork = Array.isArray(meta.artwork)
      ? meta.artwork.map((item) => ({
          src: typeof item.src === "string" ? item.src : "",
          sizes: typeof item.sizes === "string" ? item.sizes : "",
        }))
      : [];
    return {
      title: typeof meta.title === "string" ? meta.title : "",
      artist: typeof meta.artist === "string" ? meta.artist : "",
      album: typeof meta.album === "string" ? meta.album : null,
      artwork,
    };
  }

  /**
   * Build a raw snapshot message from the current video element and page state.
   * @param {HTMLVideoElement} video
   * @returns {Record<string, unknown>}
   */
  function buildRawSnapshot(video) {
    const now = Date.now() / 1000;
    if (isAdShowing()) {
      return { type: "snapshot", isAd: true, now };
    }
    const media = readMediaMetadata();
    const position =
      Number.isFinite(video.currentTime) && video.currentTime >= 0
        ? video.currentTime
        : 0;
    const duration =
      Number.isFinite(video.duration) && video.duration > 0
        ? video.duration
        : null;
    const playbackRate =
      Number.isFinite(video.playbackRate) && video.playbackRate > 0
        ? video.playbackRate
        : 1.0;
    return {
      type: "snapshot",
      isAd: false,
      now,
      state: derivePlaybackState(video),
      title: media.title,
      artist: media.artist,
      album: media.album,
      pageUrl: location.href,
      linkHref: readWatchLinkHref(),
      artwork: media.artwork,
      position,
      duration,
      playbackRate,
    };
  }

  /**
   * Send a snapshot to the background service worker, ignoring disconnected
   * port or invalidated extension context errors.
   * @param {HTMLVideoElement} video
   */
  function sendSnapshot(video) {
    const runtime = getChromeRuntime();
    if (runtime === null || !runtime.id) {
      return;
    }
    try {
      const result = runtime.sendMessage(buildRawSnapshot(video));
      if (result && typeof result.catch === "function") {
        result.catch(() => {
          // Swallow transient port-closed errors during service worker restarts.
        });
      }
    } catch {
      // Extension context may be invalidated after an unpack reload.
    }
  }

  /** @type {HTMLVideoElement | null} */
  let attachedVideo = null;
  /** @type {number | null} */
  let pollTimer = null;

  /** Stop the periodic playback poll timer if active. */
  function stopPolling() {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  /** Start polling the attached video element while playing. */
  function startPolling() {
    if (pollTimer !== null) {
      return;
    }
    pollTimer = window.setInterval(() => {
      if (attachedVideo === null || !attachedVideo.isConnected) {
        stopPolling();
        return;
      }
      if (attachedVideo.paused || attachedVideo.ended) {
        stopPolling();
        return;
      }
      sendSnapshot(attachedVideo);
    }, POLL_INTERVAL_MS);
  }

  /**
   * Handle any media lifecycle event on the attached video element.
   * @param {Event} event
   */
  function handleVideoEvent(event) {
    const video = event.currentTarget;
    if (!(video instanceof HTMLVideoElement)) {
      return;
    }
    if (!video.paused && !video.ended) {
      startPolling();
    } else {
      stopPolling();
    }
    sendSnapshot(video);
  }

  /** Detach all listeners from the currently tracked video element. */
  function detachVideo() {
    if (attachedVideo !== null) {
      for (const name of VIDEO_EVENTS) {
        attachedVideo.removeEventListener(name, handleVideoEvent);
      }
      attachedVideo = null;
    }
    stopPolling();
  }

  /**
   * Attach media listeners to `video`, replacing any previous attachment.
   * @param {HTMLVideoElement} video
   */
  function attachVideo(video) {
    if (video === attachedVideo) {
      return;
    }
    detachVideo();
    attachedVideo = video;
    for (const name of VIDEO_EVENTS) {
      video.addEventListener(name, handleVideoEvent);
    }
    if (!video.paused && !video.ended) {
      startPolling();
      sendSnapshot(video);
    }
  }

  /** Locate the active YouTube Music <video> element and bind listeners. */
  function discoverVideo() {
    const video = document.querySelector("video");
    if (video instanceof HTMLVideoElement) {
      attachVideo(video);
    } else if (attachedVideo !== null && !attachedVideo.isConnected) {
      detachVideo();
    }
  }

  const observer = new MutationObserver(() => {
    discoverVideo();
  });
  observer.observe(document.documentElement, {
    childList: true,
    subtree: true,
  });

  discoverVideo();
})();
