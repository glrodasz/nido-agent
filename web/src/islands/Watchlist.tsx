import type { ComponentChildren } from "preact";
import { t } from "../i18n";
import type { TitleInfo } from "../logic/api";
import type { MarkChange, Profile, TitleMark, TitleResult, WatchlistItem } from "../logic/types";
import Icon, { type IconName } from "./Icon";
import Spinner, { usePending } from "./Spinner";
import { type Entry, fromMark, info, useTitleRows } from "./TitleRows";

interface Props {
  items: WatchlistItem[];
  onWatched: (item: WatchlistItem, watched: boolean) => Promise<void>;
  onRemove: (item: WatchlistItem) => Promise<void>;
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
function MarkBadges({ mark }: { mark: TitleMark | undefined }) {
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

export default function Watchlist({
  items,
  onWatched,
  onRemove,
  marks,
  onMark,
  profile,
  savedKeys,
  onToggleSave,
}: Props) {
  const [pending, track] = usePending();
  const busy = pending !== null;
  const markByKey = new Map(marks.map((m) => [m.key, m]));
  const titleRow = useTitleRows({ marks, onMark, profile, savedKeys, onToggleSave });
  const row = (e: Entry, actions: ComponentChildren) =>
    titleRow(e, actions, <MarkBadges mark={markByKey.get(e.key)} />);

  // A hidden title stays out of every list that suggests what to put on.
  const onRepeat = marks
    .filter((m) => m.rewatch && !m.ban_active)
    .sort((a, b) => a.name.localeCompare(b.name));
  if (items.length === 0 && onRepeat.length === 0) {
    return (
      <div class="empty">
        <h2 class="section-title">{t.watchlist.emptyTitle}</h2>
        <p class="muted">{t.watchlist.emptyBody}</p>
      </div>
    );
  }

  const itemActions = (item: WatchlistItem) => {
    const key = fromItem(item).key;
    return (
      <>
        <button
          type="button"
          class={item.watched ? "key key-small key-on" : "key key-small"}
          aria-pressed={item.watched}
          aria-busy={pending === `watched:${key}`}
          disabled={busy}
          onClick={() => track(`watched:${key}`, () => onWatched(item, !item.watched))}
        >
          {pending === `watched:${key}` ? <Spinner /> : <Icon name="eye" />}
          {t.watchlist.watched}
        </button>
        <button
          type="button"
          class="link link-quiet"
          aria-busy={pending === `remove:${key}`}
          disabled={busy}
          onClick={() => track(`remove:${key}`, () => onRemove(item))}
        >
          {pending === `remove:${key}` && <Spinner />}
          {t.watchlist.remove}
        </button>
      </>
    );
  };

  const list = (group: WatchlistItem[]) => (
    <ul class="watchlist">{group.map((item) => row(fromItem(item), itemActions(item)))}</ul>
  );
  const toWatch = items.filter((i) => !i.watched);
  const watched = items.filter((i) => i.watched);
  return (
    <div class="lists">
      {toWatch.length > 0 && (
        <>
          <h2 class="section-title section-title-icon">
            <Icon name="bookmark" /> {t.watchlist.toWatch}
          </h2>
          {list(toWatch)}
        </>
      )}
      {onRepeat.length > 0 && (
        <section class="on-repeat">
          <h2 class="section-title section-title-icon">
            <Icon name="repeat" /> {t.watchlist.onRepeat}
          </h2>
          <p class="muted">{t.watchlist.onRepeatBody}</p>
          <ul class="watchlist">
            {onRepeat.map((m) =>
              row(
                fromMark(m),
                <button
                  type="button"
                  class="link link-quiet"
                  aria-busy={pending === `repeat:${m.key}`}
                  disabled={busy}
                  onClick={() =>
                    track(`repeat:${m.key}`, () => onMark(info(fromMark(m)), { rewatch: false }))
                  }
                >
                  {pending === `repeat:${m.key}` && <Spinner />}
                  {t.watchlist.remove}
                </button>,
              ),
            )}
          </ul>
        </section>
      )}
      {watched.length > 0 && (
        <>
          <h2 class="section-title section-title-icon">
            <Icon name="eye" /> {t.watchlist.watchedList}
          </h2>
          {list(watched)}
        </>
      )}
    </div>
  );
}
