/** How far the mouse must travel before a press becomes a drag instead of a click. */
export const DRAG_THRESHOLD_PX = 5;

export const isDrag = (startX: number, x: number) => Math.abs(x - startX) > DRAG_THRESHOLD_PX;

/**
 * Lets a horizontally scrolling row be dragged with the mouse, like a touch swipe. The row gets
 * `can-drag` while it has more than fits (grab cursor) and `is-dragging` during a drag. A drag
 * never presses what is under the mouse: the click that would follow it is swallowed. Touch,
 * pen, wheel and keyboard keep the browser's own scrolling. Returns the function that undoes it.
 */
export function attachDragScroll(row: HTMLElement): () => void {
  let startX = 0;
  let startScroll = 0;
  let pressed = false;
  let dragging = false;
  let swallowTimer: ReturnType<typeof setTimeout> | undefined;

  const measure = () => row.classList.toggle("can-drag", row.scrollWidth > row.clientWidth + 1);

  const swallowClick = (e: Event) => {
    e.preventDefault();
    e.stopPropagation();
  };
  const stopSwallowing = () => {
    clearTimeout(swallowTimer);
    row.removeEventListener("click", swallowClick, true);
  };

  const onMove = (e: PointerEvent) => {
    if (!pressed) return;
    if (!dragging) {
      if (!isDrag(startX, e.clientX)) return;
      dragging = true;
      row.classList.add("is-dragging");
    }
    e.preventDefault();
    row.scrollLeft = startScroll - (e.clientX - startX);
  };

  const onUp = () => {
    if (!pressed) return;
    pressed = false;
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    window.removeEventListener("pointercancel", onUp);
    if (!dragging) return;
    dragging = false;
    row.classList.remove("is-dragging");
    // The click the browser sends right after the release belongs to the drag.
    row.addEventListener("click", swallowClick, true);
    swallowTimer = setTimeout(stopSwallowing, 0);
  };

  const onDown = (e: PointerEvent) => {
    if (e.pointerType !== "mouse" || e.button !== 0) return;
    measure();
    if (!row.classList.contains("can-drag")) return;
    stopSwallowing();
    pressed = true;
    dragging = false;
    startX = e.clientX;
    startScroll = row.scrollLeft;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  };

  // Otherwise the browser starts dragging the poster image or the link itself.
  const onNativeDrag = (e: Event) => e.preventDefault();

  measure();
  const resized = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
  resized?.observe(row);
  row.addEventListener("pointerenter", measure);
  row.addEventListener("pointerdown", onDown);
  row.addEventListener("dragstart", onNativeDrag);

  return () => {
    onUp();
    stopSwallowing();
    resized?.disconnect();
    row.removeEventListener("pointerenter", measure);
    row.removeEventListener("pointerdown", onDown);
    row.removeEventListener("dragstart", onNativeDrag);
    row.classList.remove("can-drag", "is-dragging");
  };
}
