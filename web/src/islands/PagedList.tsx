import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { fmt, t } from "../i18n";
import { listPage } from "../logic/format";
import Icon from "./Icon";

interface Props<T> {
  items: T[];
  // The list's name, for the pager's accessible label.
  label: string;
  children: (item: T) => ComponentChildren;
}

/** A list of the Watchlist tab, ten titles at a time. A list that fits shows no pager; a longer
 * one gets Previous and Next under it, with which titles are showing between them. */
export default function PagedList<T>({ items, label, children }: Props<T>) {
  const [wanted, setWanted] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  const turned = useRef(false);
  const { rows, page, pages, from, to } = listPage(items, wanted);

  // A new page starts at its first title: the pager sits under the last one, so without this
  // the reader would land on the end of the page they asked for.
  useEffect(() => {
    if (!turned.current) return;
    turned.current = false;
    const el = list.current;
    if (!el) return;
    // Above the fold or under the sticky header, whose height the scroll margin stands for.
    const clear = Number.parseFloat(getComputedStyle(el).scrollMarginTop) || 0;
    if (el.getBoundingClientRect().top < clear) el.scrollIntoView({ block: "start" });
  }, [page]);

  const turn = (to: number) => {
    turned.current = true;
    setWanted(to);
  };

  return (
    <div class="paged-list" ref={list}>
      <ul class="watchlist">{rows.map(children)}</ul>
      {pages > 1 && (
        <nav class="pager" aria-label={fmt(t.pager.label, { list: label })}>
          <button
            type="button"
            class="btn btn-small btn-with-icon"
            disabled={page === 0}
            onClick={() => turn(page - 1)}
          >
            <Icon name="chevron-left" />
            {t.pager.previous}
          </button>
          <span class="pager-range muted" aria-live="polite">
            {fmt(t.pager.range, { from, to, total: items.length })}
          </span>
          <button
            type="button"
            class="btn btn-small btn-with-icon"
            disabled={page === pages - 1}
            onClick={() => turn(page + 1)}
          >
            {t.pager.next}
            <Icon name="chevron-right" />
          </button>
        </nav>
      )}
    </div>
  );
}
