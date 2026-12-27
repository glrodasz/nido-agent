import type { ComponentChildren } from "preact";
import { useContext, useEffect, useId, useRef, useState } from "preact/hooks";
import { fmt, t } from "../i18n";
import { api } from "../logic/api";
import { posterHue, yearSpan } from "../logic/format";
import type { RelatedItem, RelatedKind, RelatedList, TitleResult } from "../logic/types";
import { FamilyTitlesContext, ReplaceCardContext } from "./FamilyTitles";
import Icon from "./Icon";
import ScrollRow from "./ScrollRow";
import Spinner from "./Spinner";
import TitleCard from "./TitleCard";
import { lockScroll } from "../logic/scrollLock";

interface Props {
  result: TitleResult;
  services: string[];
  showRegion: boolean;
  onToggleSave: (result: TitleResult) => Promise<void>;
  youngest: number;
  watchingYoungest: number;
  // The card's own details (ages, every offer, guidance): the first tab.
  details: ComponentChildren;
  // What sits at the right end of the tab row: "Don't suggest" and what the list adds.
  end?: ComponentChildren;
  // Whether there is anything there, so an empty group never takes a line on phones.
  hasEnd?: boolean;
}

type Tab = "details" | RelatedKind;

const keyOf = (i: Pick<RelatedItem, "media_type" | "tmdb_id">) => `${i.media_type}:${i.tmdb_id}`;

/**
 * The tabs along the bottom of a card: its details, and its Collection and Similar lists. All
 * start closed, and pressing the open one closes it. Nothing is asked of the server until
 * Collection or Similar is pressed; then its posters show under the tabs, and a poster opens that title's full card over the
 * page, or in place of the card already open there. Part of every TitleCard, so it is the same wherever a card shows.
 */
export default function RelatedTitles({
  result,
  services,
  showRegion,
  onToggleSave,
  youngest,
  watchingYoungest,
  details,
  end,
  hasEnd = Boolean(end),
}: Props) {
  const family = useContext(FamilyTitlesContext);
  // Inside another card's dialog: a poster swaps that dialog's card.
  const replaceCard = useContext(ReplaceCardContext);
  const [shown, setShown] = useState<Tab | null>(null);
  const [lists, setLists] = useState<Partial<Record<RelatedKind, RelatedList>>>({});
  const [loading, setLoading] = useState<RelatedKind | null>(null);
  const [opening, setOpening] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [card, setCard] = useState<TitleResult | null>(null);
  const panelId = useId();

  // Outside the app (no family to judge a list for) the card still shows its own details.
  const tabs: Tab[] = !family
    ? ["details"]
    : result.collection_id
      ? ["details", "collection", "similar"]
      : ["details", "similar"];
  const busy = loading !== null || opening !== null;

  async function toggle(kind: Tab) {
    setError(null);
    if (shown === kind) return setShown(null);
    if (kind !== "details" && !lists[kind]) {
      setLoading(kind);
      try {
        // Judged for whoever is watching now, like the card's verdict.
        const age = watchingYoungest !== youngest ? watchingYoungest : undefined;
        const list = await api.related(kind, result.media_type, result.tmdb_id, age);
        setLists((all) => ({ ...all, [kind]: list }));
      } catch (err) {
        setError(err instanceof Error ? err.message : t.related.failed);
        return;
      } finally {
        setLoading(null);
      }
    }
    setShown(kind);
  }

  async function open(item: RelatedItem) {
    setError(null);
    setOpening(keyOf(item));
    try {
      const next = await api.details(item.media_type, item.tmdb_id, keyOf(result));
      (replaceCard ?? setCard)(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.watchlist.detailsFailed);
    } finally {
      setOpening(null);
    }
  }

  const list = shown && shown !== "details" ? lists[shown] : undefined;
  const label = (tab: Tab) => (tab === "details" ? t.card.details : t.related[tab]);
  const icon = (tab: Tab) =>
    tab === "details" ? "info" : tab === "collection" ? "layers" : "sparkles";
  const flag = (item: RelatedItem) =>
    item.current
      ? t.related.current
      : item.fit === "age"
        ? fmt(t.related.ageOver, { age: item.age ?? "" })
        : item.fit === "hidden"
          ? t.related.hidden
          : item.fit === "unavailable"
            ? t.related.unavailable
            : null;

  return (
    <div class="related">
      <div class="card-tabs">
        {tabs.map((tab) => (
          <button
            key={tab}
            type="button"
            class="card-tab"
            aria-expanded={shown === tab}
            aria-controls={panelId}
            aria-busy={loading === tab}
            disabled={busy}
            onClick={() => toggle(tab)}
          >
            {loading === tab ? <Spinner /> : <Icon name={icon(tab)} />}
            {label(tab)}
            <span class="sr-only"> — {result.title}</span>
          </button>
        ))}
        {hasEnd && <div class="card-tabs-end">{end}</div>}
      </div>
      {error && (
        <p class="wl-error" role="alert">
          {error}
        </p>
      )}
      <div id={panelId}>
        {shown === "details" && <div class="more">{details}</div>}
        {list && shown && shown !== "details" && (
          <section class="related-panel" aria-label={t.related[shown]}>
            {list.items.length === 0 || (shown === "collection" && list.items.every((i) => i.current)) ? (
              <p class="muted related-note">
                {shown === "collection" ? t.related.emptyCollection : t.related.emptySimilar}
              </p>
            ) : (
              <>
                <p class="muted related-note">
                  {shown === "collection"
                    ? list.name
                      ? fmt(t.related.collectionHint, { name: list.name })
                      : t.related.collectionHintPlain
                    : t.related.similarHint}
                </p>
                <ScrollRow class="related-strip">
                  {list.items.map((item, i) => {
                    const badge = flag(item);
                    const dim = item.fit !== "ok" && !item.current;
                    const body = (
                      <>
                        <span class="related-poster">
                          <StripPoster item={item} />
                          {shown === "collection" && <span class="related-n">{i + 1}</span>}
                          {badge && (
                            <span class={item.current ? "related-flag related-here" : "related-flag"}>
                              {badge}
                            </span>
                          )}
                          {opening === keyOf(item) && (
                            <span class="related-busy">
                              <Spinner />
                            </span>
                          )}
                        </span>
                        <span class="related-name">{item.title}</span>
                        {item.year && <span class="muted related-year">{item.year}</span>}
                      </>
                    );
                    return (
                      <li key={keyOf(item)} class={dim ? "related-item related-dim" : "related-item"}>
                        {item.current ? (
                          <span class="related-open" aria-current="true">
                            {body}
                          </span>
                        ) : (
                          <button
                            type="button"
                            class="related-open"
                            aria-busy={opening === keyOf(item)}
                            disabled={busy}
                            onClick={() => open(item)}
                          >
                            {body}
                            <span class="sr-only">{t.watchlist.showDetails}</span>
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ScrollRow>
              </>
            )}
          </section>
        )}
      </div>
      {card && family && (
        <TitleDialog card={card} onClose={() => setCard(null)} onReplace={setCard}>
          <TitleCard
            // A new title starts as a fresh card: nothing left open from the one before.
            key={keyOf(card)}
            result={card}
            services={services}
            showRegion={showRegion}
            saved={family.savedKeys.has(keyOf(card))}
            onToggleSave={onToggleSave}
            mark={family.marks.get(keyOf(card)) ?? null}
            youngest={youngest}
            watchingYoungest={watchingYoungest}
            onMark={(change) => family.onMark(card, change)}
          />
        </TitleDialog>
      )}
    </div>
  );
}

function StripPoster({ item }: { item: RelatedItem }) {
  const [failed, setFailed] = useState(false);
  return item.poster_url && !failed ? (
    <img src={item.poster_url} alt="" width={104} height={156} loading="lazy" onError={() => setFailed(true)} />
  ) : (
    <span class="poster-empty" style={{ "--hue": posterHue(item.tmdb_id) }} aria-hidden="true" />
  );
}

/** A title's full card over the page: a native modal dialog, like the poster and trailer viewer. */
function TitleDialog({
  card,
  onClose,
  onReplace,
  children,
}: {
  card: TitleResult;
  onClose: () => void;
  onReplace: (card: TitleResult) => void;
  children: preact.ComponentChildren;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  // The card's own title has scrolled under the bar: the bar names the title instead.
  const [covered, setCovered] = useState(false);
  const title = card.title;

  // Another title took the dialog over: start at its top.
  useEffect(() => {
    scroller.current?.scrollTo?.(0, 0);
    setCovered(false);
    const root = scroller.current;
    const heading = root?.querySelector(".card-head h3");
    if (!root || !heading || typeof IntersectionObserver === "undefined") return;
    const watcher = new IntersectionObserver(([entry]) => setCovered(!entry.isIntersecting), { root });
    watcher.observe(heading);
    return () => watcher.disconnect();
  }, [keyOf(card)]);

  const meta = [
    yearSpan(card),
    card.media_type === "tv" ? t.card.series : t.card.movie,
    card.runtime_min
      ? fmt(card.media_type === "tv" ? t.card.perEpisode : t.card.minutes, { n: card.runtime_min })
      : null,
  ].filter(Boolean);

  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal?.();
    return lockScroll();
  }, []);

  return (
    <dialog
      ref={ref}
      class="title-dialog"
      aria-label={title}
      onClose={(e) => {
        // A dialog inside this one (a poster, a trailer) closes on its own.
        if (e.target === e.currentTarget) onClose();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) ref.current?.close();
      }}
    >
      {/* The close button's bar stays put; only the card under it scrolls. */}
      <div class="title-dialog-bar">
        {/* Says again what the card under it already names, so screen readers skip it. */}
        <div class={covered ? "title-dialog-name shown" : "title-dialog-name"} aria-hidden="true">
          {card.poster_url ? (
            <img class="title-dialog-thumb" src={card.poster_url} alt="" />
          ) : (
            <span class="title-dialog-thumb poster-empty" style={{ "--hue": posterHue(card.tmdb_id) }} />
          )}
          <span class="title-dialog-text">
            <strong>{card.title}</strong>
            <span class="muted">{meta.join(" · ")}</span>
          </span>
        </div>
        <button type="button" class="title-dialog-close" onClick={() => ref.current?.close()}>
          <Icon name="x" />
          <span class="sr-only">{t.card.close}</span>
        </button>
      </div>
      <div ref={scroller} class="title-dialog-body">
        <ReplaceCardContext.Provider value={onReplace}>{children}</ReplaceCardContext.Provider>
      </div>
    </dialog>
  );
}
