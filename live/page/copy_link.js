// The picker's Copy link: copies the page's full address,
// whose `?cells=` carries the setup shown, so a link opens it on another
// device. The clipboard answers `Copied` for a moment. Where it is refused
// (a page served over plain http to another device is not a secure context
// and has no clipboard at all), the address is shown selected in a read-only
// field to copy by hand. Built with DOM calls alone (the relay's CSP).

/** How long the button says it copied. */
export const COPIED_MS = 2000;

const COPY_TEXT = "Copy link";
const COPIED_TEXT = "Copied";
const FIELD_LABEL = "Page address";

/**
 * What Copy link needs: the address, the clipboard, and the page's timer.
 * @typedef {object} CopySeams
 * @property {() => string} address  the page's full address, `location.href`
 * @property {(text: string) => Promise<void> | void} copy  the clipboard's
 *   writeText; it may throw at once, or reject
 * @property {(ms: number, run: () => void) => () => void} after
 */

/**
 * Whether `copy` took `text`: false for a throw or a refusal alike.
 * @param {CopySeams["copy"]} copy
 * @param {string} text
 * @returns {Promise<boolean>}
 */
async function copied(copy, text) {
  try {
    await copy(text);
    return true;
  } catch {
    return false;
  }
}

/**
 * The read-only field in `box` holding `address`, made on the first refusal,
 * then focused and selected so a hand copy takes all of it.
 * @param {Document} doc
 * @param {HTMLElement} box
 * @param {string} address
 */
function showAddress(doc, box, address) {
  let field = /** @type {HTMLInputElement | null} */ (
    box.querySelector("input")
  );
  if (!field) {
    field = doc.createElement("input");
    field.type = "text";
    field.className = "picker-address";
    field.readOnly = true;
    field.setAttribute("aria-label", FIELD_LABEL);
    box.append(field);
  }
  field.value = address;
  field.focus();
  field.select();
}

/**
 * The Copy link button, in its box.
 * @param {Document} doc
 * @param {CopySeams} seams
 * @returns {HTMLElement}
 */
export function copyLinkControl(doc, seams) {
  const box = doc.createElement("div");
  box.className = "picker-copy";
  const button = doc.createElement("button");
  button.type = "button";
  button.className = "picker-copy-button";
  button.textContent = COPY_TEXT;
  let cancel = () => {};
  button.addEventListener("click", async () => {
    const address = seams.address();
    if (!(await copied(seams.copy, address))) {
      showAddress(doc, box, address);
      return;
    }
    cancel();
    button.textContent = COPIED_TEXT;
    cancel = seams.after(COPIED_MS, () => {
      button.textContent = COPY_TEXT;
    });
  });
  box.append(button);
  return box;
}
