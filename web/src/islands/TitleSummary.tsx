import type { ComponentChildren } from "preact";
import { useEffect, useState } from "preact/hooks";
import { fmt, formatNumber, t } from "../i18n";
import { api } from "../logic/api";
import { posterHue } from "../logic/format";
import type { TitleResult } from "../logic/types";
import Icon from "./Icon";
import { type Entry, Poster } from "./TitleRows";

interface Props {
  entry: Entry;
  // What the list already says about the title, such as why it is hidden.
  children?: ComponentChildren;
}

/** A title at a glance, for a dialog that asks about it: the row's small poster, year, type and
 * length, and the card's IMDb score. The length and score come from the title's details, which
 * are free to read; until they arrive, or if they fail, it shows what the list already knows. */
export default function TitleSummary({ entry, children }: Props) {
  const [details, setDetails] = useState<TitleResult | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let current = true;
    api
      .details(entry.media_type, entry.tmdb_id)
      .then((result) => current && setDetails(result))
      .catch(() => {})
      .finally(() => current && setLoading(false));
    return () => {
      current = false;
    };
  }, [entry.media_type, entry.tmdb_id]);

  const series = entry.media_type === "tv";
  const meta = [
    entry.year,
    series ? t.card.series : t.card.movie,
    details?.runtime_min
      ? fmt(series ? t.card.perEpisode : t.card.minutes, { n: details.runtime_min })
      : null,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <div class="title-summary">
      <Poster url={entry.poster_url} hue={posterHue(entry.tmdb_id)} />
      <div class="title-summary-text" aria-busy={loading}>
        <span class="muted">{meta}</span>
        {loading ? (
          <span class="skeleton skeleton-line skeleton-short" aria-hidden="true" />
        ) : details?.imdb ? (
          <span class="imdb">
            <Icon name="star" filled />
            IMDb{" "}
            <strong>
              {formatNumber(details.imdb.score, {
                minimumFractionDigits: 1,
                maximumFractionDigits: 1,
              })}
            </strong>
          </span>
        ) : (
          details && <span class="imdb">{t.card.noImdb}</span>
        )}
        {children}
      </div>
    </div>
  );
}
