import type { ComponentChildren } from "preact";
import { useState } from "preact/hooks";
import { t } from "../i18n";
import { api, type TitleInfo } from "../logic/api";
import { posterHue } from "../logic/format";
import type { MarkChange, MediaType, Profile, TitleMark, TitleResult } from "../logic/types";
import Icon from "./Icon";
import Spinner from "./Spinner";
import TitleCard from "./TitleCard";

/** One row of a list: what a saved item and a marked title have in common. */
export interface Entry {
  key: string;
  media_type: MediaType;
  tmdb_id: number;
  name: string;
  year: number | null;
  poster_url: string | null;
}

export const fromMark = (m: TitleMark): Entry => ({
  key: m.key,
  media_type: m.title.media_type,
  tmdb_id: m.title.tmdb_id,
  name: m.name,
  year: m.year,
  poster_url: m.poster_url,
});

export const info = (e: Entry): TitleInfo => ({
  media_type: e.media_type,
  tmdb_id: e.tmdb_id,
  title: e.name,
  year: e.year,
  poster_url: e.poster_url,
});

interface Options {
  marks: TitleMark[];
  onMark: (info: TitleInfo, change: MarkChange) => Promise<void>;
  profile: Profile;
  savedKeys: Set<string>;
  onToggleSave: (result: TitleResult) => Promise<void>;
}

/** Rows of saved or marked titles that open into the title's full card, marks included.
 * `note` sits beside the closed row's year and type; `actions` follow the row and move to the
 * right end of the card's last row once it is open, before Hide details, unless the card gets
 * its own `cardActions` (null for none: never repeat a control the card already has). */
export function useTitleRows({ marks, onMark, profile, savedKeys, onToggleSave }: Options) {
  // Opening details is a read, so it never blocks the actions on other rows.
  const [opening, setOpening] = useState<string | null>(null);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [details, setDetails] = useState<Record<string, TitleResult>>({});
  const [failed, setFailed] = useState<Record<string, string>>({});
  const markByKey = new Map(marks.map((m) => [m.key, m]));
  const youngest = Math.min(...profile.children_ages);

  function close(key: string) {
    setOpen((all) => {
      const next = new Set(all);
      next.delete(key);
      return next;
    });
  }

  async function toggle(e: Entry) {
    if (open.has(e.key)) return close(e.key);
    if (opening !== null) return;
    if (!details[e.key]) {
      setOpening(e.key);
      try {
        const result = await api.details(e.media_type, e.tmdb_id);
        setDetails((all) => ({ ...all, [e.key]: result }));
        setFailed(({ [e.key]: _, ...rest }) => rest);
      } catch (err) {
        setFailed((all) => ({
          ...all,
          [e.key]: err instanceof Error ? err.message : t.watchlist.detailsFailed,
        }));
        return;
      } finally {
        setOpening(null);
      }
    }
    setOpen((all) => new Set(all).add(e.key));
  }

  return function row(
    e: Entry,
    actions: ComponentChildren,
    note?: ComponentChildren,
    cardActions: ComponentChildren = actions,
  ) {
    const isOpen = open.has(e.key) && details[e.key];
    const meta = [e.year, e.media_type === "tv" ? t.card.series : t.card.movie]
      .filter(Boolean)
      .join(" · ");
    const hide = (
      <button type="button" class="link link-quiet" onClick={() => close(e.key)}>
        <span class="chev-up">
          <Icon name="chevron-down" />
        </span>
        {t.watchlist.hideDetails}
      </button>
    );
    return (
      <li key={e.key} class="wl-entry">
        {isOpen ? (
          <TitleCard
            result={details[e.key]}
            services={profile.services}
            showRegion={profile.regions.length > 1}
            saved={savedKeys.has(e.key)}
            onToggleSave={onToggleSave}
            mark={markByKey.get(e.key) ?? null}
            youngest={youngest}
            onMark={(change) => onMark(info(e), change)}
            end={
              <>
                {cardActions}
                {hide}
              </>
            }
          />
        ) : (
          <div class="wl-item">
            <button
              type="button"
              class="wl-open"
              aria-expanded={false}
              aria-busy={opening === e.key}
              disabled={opening !== null && opening !== e.key}
              onClick={() => toggle(e)}
            >
              <Poster url={e.poster_url} hue={posterHue(e.tmdb_id)} />
              <span class="wl-text">
                <strong>{e.name}</strong>
                <span class="muted">
                  {meta}
                  {note}
                </span>
                {failed[e.key] && (
                  <span class="wl-error" role="alert">
                    {failed[e.key]}
                  </span>
                )}
              </span>
              <span class="wl-chev" aria-hidden="true">
                {opening === e.key ? <Spinner /> : <Icon name="chevron-down" />}
              </span>
              <span class="sr-only">{t.watchlist.showDetails}</span>
            </button>
            {actions}
          </div>
        )}
      </li>
    );
  };
}

export function Poster({ url, hue }: { url: string | null; hue: number }) {
  const [failed, setFailed] = useState(false);
  return url && !failed ? (
    <img src={url} alt="" width={46} height={69} loading="lazy" onError={() => setFailed(true)} />
  ) : (
    <span class="poster-empty small" style={{ "--hue": hue }} aria-hidden="true" />
  );
}
