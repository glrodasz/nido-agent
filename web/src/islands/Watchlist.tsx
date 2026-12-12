import type { ComponentChildren } from "preact";
import { t } from "../i18n";
import type { TitleInfo } from "../logic/api";
import { onRepeatTitles, toWatchItems } from "../logic/format";
import type { MarkChange, Profile, TitleMark, TitleResult, WatchlistItem } from "../logic/types";
import Icon, { type IconName } from "./Icon";
import PagedList from "./PagedList";
import Spinner, { usePending } from "./Spinner";
import { type Entry, fromMark, info, useTitleRows } from "./TitleRows";

interface Props {
  // Saved to watch: none of them is marked seen.
  items: WatchlistItem[];
  marks: TitleMark[];
  onMark: (info: TitleInfo, change: MarkChange) => Promise<void>;
  profile: Profile;
  savedKeys: Set<string>;
  onToggleSave: (result: TitleResult) => Promise<void>;
}

const fromItem = (i: WatchlistItem): Entry => ({
  key: `${i.title.media_type}:${i.title.tmdb_id}`,
  media_type: i.title.media_type,
  tmdb_id: i.title.tmdb_id,
  name: i.name,
  year: i.year,
  poster_url: i.poster_url,
});

/** The marks a family already set, shown on the closed row so nobody has to open it to see them. */
export function MarkBadges({ mark }: { mark: TitleMark | undefined }) {
  if (!mark) return null;
  const on = [
    mark.liked_adults && (["heart", t.marks.likedAdults] as const),
    mark.disliked_adults && (["thumbs-down", t.marks.dislikedAdults] as const),
    mark.liked_child && (["smile", t.marks.likedChild] as const),
    mark.disliked_child && (["frown", t.marks.dislikedChild] as const),
    mark.rewatch && (["repeat", t.marks.rewatch] as const),
  ].filter(Boolean) as (readonly [IconName, string])[];
  if (on.length === 0) return null;
  return (
    <span class="wl-badges">
      {on.map(([icon, label]) => (
        <span
          key={icon}
          class={icon === "thumbs-down" || icon === "frown" ? "wl-badge wl-badge-no" : "wl-badge"}
          title={label}
        >
          <Icon name={icon} filled={icon === "heart"} />
          <span class="sr-only">{label}</span>
        </span>
      ))}
    </span>
  );
}

/** The family's two lists. A title sits in one only: to watch until it is marked seen, and on
 * repeat when the kids ask for it again. Seen alone is a mark on the card, not a list. Each list
 * has the last title added first and shows a page at a time. */
export default function Watchlist({ items, marks, onMark, profile, savedKeys, onToggleSave }: Props) {
  const [pending, track] = usePending();
  const busy = pending !== null;
  const markByKey = new Map(marks.map((m) => [m.key, m]));
  const titleRow = useTitleRows({ marks, onMark, profile, savedKeys, onToggleSave });

  const onRepeat = onRepeatTitles(marks);
  const toWatch = toWatchItems(items, marks);
  if (toWatch.length === 0 && onRepeat.length === 0) {
    return (
      <div class="empty">
        <h2 class="section-title">{t.watchlist.emptyTitle}</h2>
        <p class="muted">{t.watchlist.emptyBody}</p>
      </div>
    );
  }

  // A closed row carries one action; the open card has every mark, so it needs none.
  const row = (e: Entry, action: string, change: MarkChange, label: ComponentChildren, primary = false) =>
    titleRow(
      e,
      <button
        type="button"
        class={primary ? "key key-small" : "link link-quiet"}
        aria-busy={pending === `${action}:${e.key}`}
        disabled={busy}
        onClick={() => track(`${action}:${e.key}`, () => onMark(info(e), change))}
      >
        {pending === `${action}:${e.key}` ? <Spinner /> : primary && <Icon name="eye" />}
        {label}
      </button>,
      <MarkBadges mark={markByKey.get(e.key)} />,
      null,
    );

  const section = <T,>(
    icon: IconName,
    title: string,
    body: string,
    entries: T[],
    render: (entry: T) => ComponentChildren,
  ) =>
    entries.length > 0 && (
      <section class="list-section">
        <div class="list-heading">
          <h2 class="section-title section-title-icon">
            <Icon name={icon} /> {title}
          </h2>
          <span class="hidden-count">{entries.length}</span>
        </div>
        <p class="muted">{body}</p>
        <PagedList items={entries} label={title}>
          {render}
        </PagedList>
      </section>
    );

  return (
    <div class="lists">
      {section("bookmark", t.watchlist.toWatch, t.watchlist.toWatchBody, toWatch, (i) =>
        row(fromItem(i), "seen", { seen: true }, t.marks.seen, true),
      )}
      {section("repeat", t.watchlist.onRepeat, t.watchlist.onRepeatBody, onRepeat, (m) =>
        row(fromMark(m), "repeat", { rewatch: false }, t.watchlist.remove),
      )}
    </div>
  );
}
