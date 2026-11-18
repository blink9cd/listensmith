// When the page reloads itself: the relay opens every event stream with the
// build id of the page files it serves, and a reconnect that brings another
// id means the relay was restarted with newer files than this tab runs. A
// reconnect that brings the page's own id is told to `reconnected`: a relay
// restarted with unchanged files keeps the page, but none of its own state.
// Pure: main.js passes the browser's reload in.

/**
 * A watcher fed each build id the stream brings. The first id is the page's
 * own, and each repeat of it is a reconnect, handed to `reconnected`; the
 * first different one calls `reload`, once, and every id after that is
 * ignored, so a page never reloads in a loop. Anything but a non-empty
 * string is ignored, so a page that has heard no id never reloads.
 * @param {() => void} reload
 * @param {() => void} [reconnected]  each reconnect that keeps the page's id
 * @returns {(id: unknown) => void}
 */
export function buildWatcher(reload, reconnected = () => {}) {
  /** @type {string | null} */
  let own = null;
  let reloading = false;
  return (id) => {
    if (reloading || typeof id !== "string" || id === "") {
      return;
    }
    if (own === null) {
      own = id;
    } else if (id === own) {
      reconnected();
    } else {
      reloading = true;
      reload();
    }
  };
}
