import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { t } from "../i18n";
import { attachDragScroll } from "../logic/dragScroll";
import Icon from "./Icon";

interface Props {
  // The list's own class (its gap, padding and item sizes).
  class: string;
  children: ComponentChildren;
}

/**
 * A row of posters that scrolls sideways, the same wherever one shows. With a mouse: an arrow
 * at each edge that has more to show (a page per press) and dragging the row; no scrollbar.
 * On every screen the posters fade out at an edge that cuts them, so the cut is soft.
 * On touch screens: the plain swipe, no arrows. Keyboard users move through the posters
 * themselves, so the arrows stay out of the tab order.
 */
export default function ScrollRow({ class: listClass, children }: Props) {
  const list = useRef<HTMLOListElement>(null);
  const [more, setMore] = useState({ back: false, forward: false });

  useEffect(() => {
    const row = list.current;
    if (!row) return;
    const measure = () => {
      const back = row.scrollLeft > 1;
      const forward = row.scrollLeft + row.clientWidth < row.scrollWidth - 1;
      setMore((was) => (was.back === back && was.forward === forward ? was : { back, forward }));
    };
    measure();
    const detach = attachDragScroll(row);
    const resized = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    resized?.observe(row);
    row.addEventListener("scroll", measure, { passive: true });
    return () => {
      detach();
      resized?.disconnect();
      row.removeEventListener("scroll", measure);
    };
  }, []);

  // The list can grow or shrink without changing its box (a longer list in the same row).
  useEffect(() => {
    const row = list.current;
    if (!row) return;
    const back = row.scrollLeft > 1;
    const forward = row.scrollLeft + row.clientWidth < row.scrollWidth - 1;
    if (more.back !== back || more.forward !== forward) setMore({ back, forward });
  });

  const page = (direction: 1 | -1) => {
    const row = list.current;
    if (!row) return;
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    row.scrollBy({ left: direction * row.clientWidth * 0.85, behavior: reduced ? "auto" : "smooth" });
  };

  return (
    <div
      class={`scroll-row${more.back ? " scroll-row-more-back" : ""}${more.forward ? " scroll-row-more-forward" : ""}`}
    >
      <ol ref={list} class={`${listClass} drag-scroll`}>
        {children}
      </ol>
      {more.back && (
        <button type="button" class="scroll-row-arrow scroll-row-back" tabIndex={-1} onClick={() => page(-1)}>
          <Icon name="chevron-left" />
          <span class="sr-only">{t.card.scrollBack}</span>
        </button>
      )}
      {more.forward && (
        <button type="button" class="scroll-row-arrow scroll-row-forward" tabIndex={-1} onClick={() => page(1)}>
          <Icon name="chevron-right" />
          <span class="sr-only">{t.card.scrollForward}</span>
        </button>
      )}
    </div>
  );
}
