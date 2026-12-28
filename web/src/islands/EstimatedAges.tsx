import { useEffect, useState } from "preact/hooks";
import { fmt, t } from "../i18n";
import { api, type TitleInfo } from "../logic/api";
import type { EstimatedTitle, MarkChange, Profile, TitleMark, TitleResult } from "../logic/types";
import Icon from "./Icon";
import PagedList from "./PagedList";
import Spinner, { usePending } from "./Spinner";
import { type Entry, useTitleRows } from "./TitleRows";

interface Props {
  marks: TitleMark[];
  onMark: (info: TitleInfo, change: MarkChange) => Promise<void>;
  profile: Profile;
  savedKeys: Set<string>;
  onToggleSave: (result: TitleResult) => Promise<void>;
}

const keyOf = (e: EstimatedTitle) => `${e.title.media_type}:${e.title.tmdb_id}`;

const entry = (e: EstimatedTitle): Entry => ({
  key: keyOf(e),
  media_type: e.title.media_type,
  tmdb_id: e.title.tmdb_id,
  name: e.name,
  year: e.year,
  poster_url: e.poster_url,
});

/** The titles no country rated that Nido gave an age with AI in the family's searches, the
 * latest first, so the family can see what it decided and delete an estimate to have it made
 * again. It follows the hidden titles as the last folded section of the Watchlist tab. */
export default function EstimatedAges({ marks, onMark, profile, savedKeys, onToggleSave }: Props) {
  const [items, setItems] = useState<EstimatedTitle[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [pending, track] = usePending();
  const row = useTitleRows({ marks, onMark, profile, savedKeys, onToggleSave });
  const youngest = Math.min(...profile.children_ages);

  useEffect(() => {
    let live = true;
    api
      .estimates()
      .then((found) => live && setItems(found))
      // The list is an extra: without it the tab still shows everything else.
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  if (items.length === 0) return null;

  const forget = (e: EstimatedTitle) => {
    const id = `forget:${keyOf(e)}`;
    return (
      <button
        type="button"
        class="link link-quiet"
        aria-busy={pending === id}
        disabled={pending !== null}
        onClick={() =>
          track(id, async () => {
            setError(null);
            try {
              await api.forgetEstimate(e.title.media_type, e.title.tmdb_id);
              setItems((all) => all.filter((i) => keyOf(i) !== keyOf(e)));
            } catch (err) {
              setError(err instanceof Error ? err.message : t.app.somethingWrong);
            }
          })
        }
      >
        {pending === id && <Spinner />}
        {t.estimates.delete}
      </button>
    );
  };

  const pills = (e: EstimatedTitle) => (
    <span class="why-pills">
      <span class="why-pill why-ai">
        <Icon name="bot" />
        {fmt(t.estimates.agePill, { age: e.age })}
      </span>
      {e.age > youngest && <span class="why-pill why-seen">{t.estimates.tooOld}</span>}
    </span>
  );

  return (
    <details class="fold-section estimated-ages">
      <summary>
        <h2 class="section-title section-title-icon">
          <Icon name="bot" /> {t.estimates.title}
        </h2>
        <span class="hidden-count">{items.length}</span>
        <span class="hidden-chev">
          <Icon name="chevron-down" />
        </span>
      </summary>
      <p class="muted">{t.estimates.body}</p>
      {error && <p class="notice notice-warn">{error}</p>}
      <PagedList items={items} label={t.estimates.title}>
        {(e) => row(entry(e), forget(e), pills(e), forget(e))}
      </PagedList>
    </details>
  );
}
