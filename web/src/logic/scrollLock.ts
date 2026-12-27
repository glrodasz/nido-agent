/**
 * Keeps the page still while a modal dialog is open, so a swipe scrolls the dialog and never the
 * page behind it. iPhone Safari ignores `overflow: hidden` on the page for touch, so the body is
 * pinned in place at its scroll position and put back there when the last dialog closes.
 * Dialogs can open over each other (a poster over a title's card): only the first one locks and
 * only the last one to close unlocks.
 */
let locks = 0;
let savedY = 0;

export function lockScroll(doc: Document = document): () => void {
  const win = doc.defaultView;
  if (locks === 0 && win) {
    savedY = win.scrollY;
    const body = doc.body.style;
    doc.documentElement.style.overflow = "hidden";
    body.position = "fixed";
    body.top = `-${savedY}px`;
    body.left = "0";
    body.right = "0";
    body.width = "100%";
  }
  locks += 1;

  let released = false;
  return () => {
    if (released) return;
    released = true;
    locks -= 1;
    if (locks > 0 || !win) return;
    const body = doc.body.style;
    doc.documentElement.style.overflow = "";
    body.position = "";
    body.top = "";
    body.left = "";
    body.right = "";
    body.width = "";
    win.scrollTo(0, savedY);
  };
}
