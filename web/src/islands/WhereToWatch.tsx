import { Fragment } from "preact";
import { useContext, useEffect, useState } from "preact/hooks";
import { fmt, intlLocale, t } from "../i18n";
import { api } from "../logic/api";
import { accessLabel, isIncluded, verifiedAgo } from "../logic/format";
import { languagesFor, splitPreferred } from "../logic/languages";
import type { Offer, TitleLanguages, TitleResult } from "../logic/types";
import { LanguagePrefsContext } from "./FamilyTitles";
import Spinner from "./Spinner";

// Per page load: a title opened twice asks once, and a server without a key is asked once.
const loaded = new Map<string, TitleLanguages>();
let disabled = false;

// How many languages a list shows before "+N" when the service has none the family prefers.
const SHOWN = 4;

/** The Details tab's "Where to watch": every offer, and under each the service's audio and
 * subtitle languages in that region, loaded when Details opens. */
export default function WhereToWatch({
  result,
  offers,
  services,
  showRegion,
}: {
  result: TitleResult;
  offers: Offer[];
  services: string[];
  showRegion: boolean;
}) {
  const key = `${result.media_type}:${result.tmdb_id}`;
  const [data, setData] = useState<TitleLanguages | null>(loaded.get(key) ?? null);
  const [failed, setFailed] = useState(false);
  const wanted = offers.length > 0 && !disabled && !loaded.has(key);
  const [loading, setLoading] = useState(wanted);

  useEffect(() => {
    if (!wanted) return;
    let live = true;
    api
      .languages(result.media_type, result.tmdb_id)
      .then((found) => {
        if (!found.enabled) disabled = true;
        else loaded.set(key, found);
        if (live) setData(found);
      })
      .catch(() => live && setFailed(true))
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
  }, [key]);

  const regionsOff = data?.regions.filter((r) => r.status) ?? [];
  const note = failed
    ? t.card.languagesUnavailable
    : regionsOff.some((r) => r.status === "over_limit")
      ? t.card.languagesOverLimit
      : regionsOff.length > 0
        ? t.card.languagesUnavailable
        : null;

  return (
    <section class="facts">
      <h4>{t.card.whereToWatch}</h4>
      {offers.length === 0 ? (
        <p class="muted">{t.card.noOffersFound}</p>
      ) : (
        <ul class="offers">
          {offers.map((o) => (
            <li key={`${o.region}-${o.provider}-${o.access}`}>
              <span class={isIncluded(o, services) ? "dot dot-ok" : "dot"} aria-hidden="true" />
              {o.link ? (
                <a href={o.link} target="_blank" rel="noopener">
                  {o.provider}
                </a>
              ) : (
                o.provider
              )}{" "}
              <span class="muted">
                {accessLabel(o.access)}
                {showRegion ? ` · ${o.region}` : ""} · {fmt(t.card.checked, { when: verifiedAgo(o.verified_at) })}
              </span>
              <OfferLanguages offer={o} data={data} />
            </li>
          ))}
        </ul>
      )}
      {loading && (
        <p class="hint languages-status" role="status">
          <Spinner />
          {t.card.languagesLoading}
        </p>
      )}
      {!loading && note && <p class="hint">{note}</p>}
    </section>
  );
}

function OfferLanguages({ offer, data }: { offer: Offer; data: TitleLanguages | null }) {
  const prefs = useContext(LanguagePrefsContext);
  const found = languagesFor(offer, data);
  if (!found || (found.audios.length === 0 && found.subtitles.length === 0)) return null;
  const page = intlLocale();
  return (
    <dl class="offer-languages">
      {found.audios.length > 0 && (
        <LanguageList
          label={t.card.audio}
          {...splitPreferred(found.audios, prefs.audio, page, offer.region)}
        />
      )}
      {found.subtitles.length > 0 && (
        <LanguageList
          label={t.card.subtitles}
          {...splitPreferred(found.subtitles, prefs.subtitles, page, offer.region)}
        />
      )}
    </dl>
  );
}

/** With any of the family's preferred languages: only those, highlighted, then "+N" for the
 * rest. With none: the first four, then "+N". */
function LanguageList({ label, preferred, rest }: { label: string; preferred: string[]; rest: string[] }) {
  const [all, setAll] = useState(false);
  const plain = all ? rest : preferred.length > 0 ? [] : rest.slice(0, SHOWN);
  const hidden = rest.length - plain.length;
  const items = [
    ...preferred.map((name) => (
      <mark key={name} class="lang-preferred">
        {name}
      </mark>
    )),
    ...plain.map((name) => <span key={name}>{name}</span>),
  ];
  return (
    <div>
      <dt>{label}</dt>
      <dd>
        {items.map((item, i) => (
          <Fragment key={i}>
            {i > 0 && ", "}
            {item}
          </Fragment>
        ))}
        {hidden > 0 && (
          <>
            {items.length > 0 && " "}
            <button
              type="button"
              class="link link-quiet"
              aria-label={fmt(t.card.moreLanguagesLabel, { n: hidden })}
              onClick={() => setAll(true)}
            >
              {fmt(t.card.moreLanguages, { n: hidden })}
            </button>
          </>
        )}
      </dd>
    </div>
  );
}
