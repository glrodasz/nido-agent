import { describe, expect, it } from "vitest";
import { DRAG_THRESHOLD_PX, isDrag } from "./dragScroll";

describe("isDrag", () => {
  it("keeps a press with a small wobble a click", () => {
    expect(isDrag(100, 100)).toBe(false);
    expect(isDrag(100, 100 + DRAG_THRESHOLD_PX)).toBe(false);
    expect(isDrag(100, 100 - DRAG_THRESHOLD_PX)).toBe(false);
  });

  it("turns a longer move into a drag, either way", () => {
    expect(isDrag(100, 101 + DRAG_THRESHOLD_PX)).toBe(true);
    expect(isDrag(100, 99 - DRAG_THRESHOLD_PX)).toBe(true);
  });
});
