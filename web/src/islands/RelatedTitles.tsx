import { useContext, useEffect, useId, useRef, useState } from "preact/hooks";
import { fmt, t } from "../i18n";
import { api } from "../logic/api";
import { posterHue } from "../logic/format";
import type { RelatedItem, RelatedKind, RelatedList, TitleResult } from "../logic/types";
import { FamilyTitlesContext, ReplaceCardContext } from "./FamilyTitles";
import Icon from "./Icon";
import Spinner from "./Spinner";
import TitleCard from "./TitleCard";

interface Props {
  result: TitleResult;
  services: string[];
  showRegion: boolean;
  onToggleSave: (result: TitleResult) => Promise<void>;
  youngest: number;
  watchingYoungest: number;
}

const keyOf = (i: Pick<RelatedItem, "media_type" | "tmdb_id">) => `${i.media_type}:${i.tmdb_id}`;

/**
 * A card's Collection and Similar buttons. Nothing is asked of the server until one is pressed;
 * then its posters show under the buttons, and a poster opens that title's full card over the
 * page, or in place of the card already open there. Part of every TitleCard, so it is the same wherever a card shows.
 */
export default function RelatedTitles({
  result,
  services,
  showRegion,
  onToggleSave,
  youngest,
  watchingYoungest,
}: Props) {
  const family = useContext(FamilyTitlesContext);
  // Inside another card's dialog: a poster swaps that dialog's card.
  const replaceCard = useContext(ReplaceCardContext);
  const [shown, setShown] = useState<RelatedKind | null>(null);
  const [lists, setLists] = useState<Partial<Record<RelatedKind, RelatedList>>>({});
  const [loading, setLoading] = useState<RelatedKind | null>(null);
  const [opening, setOpening] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [card, setCard] = useState<TitleResult | null>(null);
  const panelId = useId();
  if (!family) return null;

  const kinds: RelatedKind[] = result.collection_id ? ["collection", "similar"] : ["similar"];
  const busy = loading !== null || opening !== null;

  async function toggle(kind: RelatedKind) {
    setError(null);
    if (shown === kind) return setShown(null);
    if (!lists[kind]) {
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

  const list = shown ? lists[shown] : undefined;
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
      <div class="related-buttons">
        {kinds.map((kind) => (
          <button
            key={kind}
            type="button"
            class={shown === kind ? "key key-small key-on" : "key key-small"}
            aria-expanded={shown === kind}
            aria-controls={panelId}
            aria-busy={loading === kind}
            disabled={busy}
            onClick={() => toggle(kind)}
          >
            {loading === kind ? <Spinner /> : <Icon name={kind === "collection" ? "layers" : "sparkles"} />}
            {t.related[kind]}
            <span class="sr-only"> — {result.title}</span>
          </button>
        ))}
      </div>
      {error && (
        <p class="wl-error" role="alert">
          {error}
        </p>
      )}
      <div id={panelId}>
        {list && shown && (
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
                <ol class="related-strip">
                  {list.items.map((item, i) => {
                    const label = flag(item);
                    const dim = item.fit !== "ok" && !item.current;
                    const body = (
                      <>
                        <span class="related-poster">
                          <StripPoster item={item} />
                          {shown === "collection" && <span class="related-n">{i + 1}</span>}
                          {label && (
                            <span class={item.current ? "related-flag related-here" : "related-flag"}>
                              {label}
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
                </ol>
              </>
            )}
          </section>
        )}
      </div>
      {card && (
        <TitleDialog title={card.title} onClose={() => setCard(null)} onReplace={setCard}>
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
  title,
  onClose,
  onReplace,
  children,
}: {
  title: string;
  onClose: () => void;
  onReplace: (card: TitleResult) => void;
  children: preact.ComponentChildren;
}) {
  const ref = useRef<HTMLDialogElement>(null);

  // Another title took the dialog over: start at its top.
  useEffect(() => {
    ref.current?.scrollTo?.(0, 0);
  }, [title]);

  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal?.();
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
      <div class="title-dialog-body">
        <button type="button" class="title-dialog-close" onClick={() => ref.current?.close()}>
          <Icon name="x" />
          <span class="sr-only">{t.card.close}</span>
        </button>
        <ReplaceCardContext.Provider value={onReplace}>{children}</ReplaceCardContext.Provider>
      </div>
    </dialog>
  );
}
