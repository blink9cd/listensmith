// The page's animation-frame loop: draw now, and keep drawing on every frame
// while the shown view plays. The next frame is armed BEFORE the draw, so a
// draw that throws (a malformed record, say) cannot stop the loop: the next
// frame tries again, and a later event or record can put the page right.

/**
 * The browser's frame scheduler, passed in so that tests can drive it.
 * @typedef {object} Frames
 * @property {(run: () => void) => number} request  run on the next frame
 * @property {(id: number) => void} cancel  drop a requested frame
 */

/**
 * A frame loop drawing with `draw` while `playing()` holds.
 * @param {() => void} draw
 * @param {() => boolean} playing
 * @param {Frames} frames
 * @returns {{restart: () => void}}  restart draws now, replacing any frame
 *   already armed
 */
export function frameLoop(draw, playing, frames) {
  let frame = 0;
  const tick = () => {
    frame = playing() ? frames.request(tick) : 0;
    draw();
  };
  return {
    restart() {
      frames.cancel(frame);
      tick();
    },
  };
}
