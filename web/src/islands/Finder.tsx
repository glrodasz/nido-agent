import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { ApiError, api } from "../logic/api";
import {
  childLabel,
  familyLine,
  type FindKind,
  genresFor,
  isNight,
  lengthTick,
  newestFirst,
  RANGE_STOPS,
  rangeLabel,
  SCORE_STOPS,
  scoreTick,
  seenLast,
  watchingAges,
  withKind,
  withLength,
  youngestOf,
} from "../logic/format";
import type {
  AppConfig,
  MarkChange,
  Profile,
  Quota,
  SearchResult,
  TitleMark,
  TitleResult,
} from "../logic/types";
import { Fragment } from "preact";
import { fmt, genreLabel, plural, t } from "../i18n";
import AnswerFeedback from "./AnswerFeedback";
import Icon from "./Icon";
import Spinner from "./Spinner";
import RangeSlider from "./RangeSlider";
import StopSlider from "./StopSlider";
import SkeletonCard from "./SkeletonCard";
import TitleCard from "./TitleCard";
import {
  applicable,
  cycleGenre,
  type Filters,
  type GenreState,
  genreState,
  isDefault,
  profileFilters,
  type QuickChip,
  quickChips,
  searchPayload,
} from "../logic/quick";

interface Props {
  config: AppConfig;
  profile: Profile;
  savedKeys: Set<string>;
  onToggleSave: (result: TitleResult) => Promise<void>;
  marks: Map<string, TitleMark>;
  onMark: (result: TitleResult, change: MarkChange) => Promise<void>;
}

/** A question Nido could not answer: said where the cards would be, with a way to ask again. */
interface FailedAsk {
  question: string;
  problem: string;
}

/** What the cards answer when they came from Ask Nido. */
interface Answer {
  question: string;
  // The answer's entry in the quality log, which 👍/👎 rate.
  logId: string;
  // True when the question found nothing of its own and the cards are the filters' picks.
  fromFilters: boolean;
  // The server's word that the search stopped early.
  note: string | null;
}

// Cards drawn while picks load: enough to fill the screen, few enough to read as "loading".
const SKELETON_CARDS = 3;

// Below these, the ask panel says how much of today's quota the family has left.
const LOW_QUOTA = { chat: 5, search: 10 };
const QUOTA_KINDS = ["chat", "search"] as const;
type QuotaKind = (typeof QUOTA_KINDS)[number];

const SINCE_OPTIONS = (): { value: string; label: string }[] => [
  { value: "2", label: t.finder.last2 },
  { value: "5", label: t.finder.last5 },
  { value: "10", label: t.finder.last10 },
  { value: "20", label: t.finder.last20 },
  { value: "", label: t.finder.anyTime },
];

const KINDS = (): { value: FindKind; label: string }[] => [
  { value: "movie", label: t.finder.movies },
  { value: "short", label: t.finder.shorts },
  { value: "tv", label: t.finder.series },
];

// Seen titles sink to the end unless the family turned that off; remembered in this browser only.
const SEEN_LAST_KEY = "nido-seen-last";
// "newest" (default) or "rated": Nido's best-match ranking. Remembered in this browser only.
const ORDER_KEY = "nido-order";
type Order = "newest" | "rated";

// Today's picks this visit already loaded, so going back to Find from another tab does not ask
// again. The server caches them for the day too; this only saves the round trip.
let todayMemo: { key: string; result: SearchResult } | null = null;
const utcDay = () => new Date().toISOString().slice(0, 10);
const todayKey = (profile: Profile) => `${utcDay()}:${JSON.stringify(profile)}`;

function loadOrder(): Order {
  try {
    return localStorage.getItem(ORDER_KEY) === "rated" ? "rated" : "newest";
  } catch {
    return "newest";
  }
}

function loadSeenLast(): boolean {
  try {
    return localStorage.getItem(SEEN_LAST_KEY) !== "off";
  } catch {
    return true;
  }
}

const genreStateText = (state: GenreState) =>
  ({ off: t.finder.genreAny, include: t.finder.genreIncluded, exclude: t.finder.genreExcluded })[state];

export default function Finder({
  config,
  profile,
  savedKeys,
  onToggleSave,
  marks,
  onMark,
}: Props) {
  // The profile's default length and score: where the filters start and what Clear goes back to.
  const base = useMemo(() => profileFilters(profile), [profile]);
  const [filters, setFilters] = useState<Filters>(base);
  useEffect(() => setFilters(base), [base]);
  const { kind, runtime, minRuntime, minImdb, since } = filters;
  const set = (patch: Partial<Filters>) => setFilters({ ...filters, ...patch });
  const [message, setMessage] = useState("");
  const [results, setResults] = useState<SearchResult | null>(null);
  // Set when the cards came from Ask Nido; null for the filters and today's picks.
  const [answer, setAnswer] = useState<Answer | null>(null);
  const answering = answer?.question ?? null;
  // The question on its way to Nido, named beside the loading cards.
  const [asking, setAsking] = useState<string | null>(null);
  const [failedAsk, setFailedAsk] = useState<FailedAsk | null>(null);
  // True while the cards are today's picks, before the family searched or asked anything.
  const [today, setToday] = useState(false);
  const [todayLoading, setTodayLoading] = useState(false);
  // Set once the family searches or asks, so today's picks arriving late do not replace them.
  const acted = useRef(false);
  const [busy, setBusy] = useState<"search" | "chat" | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The family's use of today's quotas, as the last answers reported it.
  const [quota, setQuota] = useState<{ chat?: Quota; search?: Quota }>({});
  const session = useRef<string | null>(null);
  const askInput = useRef<HTMLInputElement>(null);
  const loadingLine = useRef<HTMLParagraphElement>(null);
  const picksList = useRef<HTMLDivElement>(null);
  const [sinkSeen, setSinkSeen] = useState(loadSeenLast);
  // Who is watching: one child by position in the profile, or the whole family (null).
  const [watching, setWatching] = useState<number | null>(null);
  // Whoever the shown cards were judged for: their misses are that viewer's, so the verdict is too.
  const [judgedFor, setJudgedFor] = useState<number | null>(null);
  useEffect(() => {
    setWatching(null);
    setJudgedFor(null);
  }, [profile]);
  const viewerAges = watchingAges(profile, watching);
  const [order, setOrder] = useState<Order>(loadOrder);
  // True while Nido estimates the age of the titles no country rated (`age_pending`).
  const [estimating, setEstimating] = useState(false);

  // Titles no country rated wait for Nido's AI age estimate, asked for once the cards show so
  // the search never waits on the model; the ones that fit join the cards.
  useEffect(() => {
    const pending = results?.age_pending ?? [];
    if (!results || pending.length === 0) return;
    let live = true;
    setEstimating(true);
    api
      .estimateAges(pending, judgedFor === null ? undefined : [judgedFor])
      .then((found) => {
        if (!live) return;
        setResults((current) => {
          if (current !== results) return current;
          const shown = new Set(current.results.map((r) => `${r.media_type}:${r.tmdb_id}`));
          const fresh = found.filter((r) => !shown.has(`${r.media_type}:${r.tmdb_id}`));
          return { ...current, results: [...current.results, ...fresh], age_pending: [] };
        });
      })
      // An estimate that fails leaves those titles out, as before it was asked for.
      .catch(() => live && setResults((current) => (current === results ? { ...current, age_pending: [] } : current)))
      .finally(() => live && setEstimating(false));
    return () => {
      live = false;
      setEstimating(false);
    };
  }, [results]);

  // Find opens on today's picks instead of an empty page; a new profile gets new picks.
  useEffect(() => {
    if (acted.current) return;
    const key = todayKey(profile);
    if (todayMemo?.key === key) {
      showToday(todayMemo.result);
      return;
    }
    let live = true;
    setTodayLoading(true);
    api
      .daily()
      .then((found) => {
        if (found.quota) setQuota((q) => ({ ...q, search: found.quota }));
        todayMemo = { key, result: found };
        if (live && !acted.current) showToday(found);
      })
      .catch((err) => {
        // Out of searches: the tag says so. Anything else leaves Find as it always was.
        if (err instanceof ApiError && err.status === 429) {
          setQuota((q) => ({ ...q, search: { used: q.search?.limit ?? 0, limit: q.search?.limit ?? 0 } }));
        }
      })
      .finally(() => live && setTodayLoading(false));
    return () => {
      live = false;
    };
  }, [profile]);

  function showToday(found: SearchResult) {
    if (found.results.length === 0) return;
    setResults(found);
    setToday(true);
    setJudgedFor(null);
    setAnswer(null);
  }

  function chooseOrder(next: Order) {
    setOrder(next);
    try {
      localStorage.setItem(ORDER_KEY, next);
    } catch {
      // Private windows can refuse storage; the order still changes for this visit.
    }
  }

  function toggleSinkSeen() {
    const next = !sinkSeen;
    setSinkSeen(next);
    try {
      localStorage.setItem(SEEN_LAST_KEY, next ? "on" : "off");
    } catch {
      // Private windows can refuse storage; the order still changes for this visit.
    }
  }

  async function run<T>(
    kind: "search" | "chat",
    work: () => Promise<T>,
    onError: (message: string) => void = setError,
  ): Promise<T | undefined> {
    setBusy(kind);
    setError(null);
    setFailedAsk(null);
    try {
      return await work();
    } catch (err) {
      // Out of today's quota: the tag under the ask box says so, no need for a second message.
      if (err instanceof ApiError && err.status === 429 && !err.retryAfter) {
        setQuota((q) => ({ ...q, [kind]: { used: q[kind]?.limit ?? 0, limit: q[kind]?.limit ?? 0 } }));
      }
      else onError(err instanceof Error ? err.message : t.app.somethingWrong);
    } finally {
      setBusy(null);
    }
  }

  async function search(e?: Event, f: Filters = filters, who: number | null = watching) {
    e?.preventDefault();
    const found = await run("search", () =>
      api.search({ ...searchPayload(f), watching: who === null ? undefined : [who] }),
    );
    if (found) {
      acted.current = true;
      setToday(false);
      setQuota((q) => ({ ...q, search: found.quota }));
      setResults(found);
      setJudgedFor(who);
      setAnswer(null);
    }
  }

  async function quick(toggle: (f: Filters) => Filters) {
    const next = toggle(filters);
    setFilters(next);
    await search(undefined, next);
  }

  // Back to the defaults. Picks the filters found are redone with them; Ask Nido's cards stay.
  async function clear() {
    setFilters(base);
    if (!results || answering !== null || today) return;
    await search(undefined, base);
  }

  // Picks the filters found are redone for whoever watches now; Ask Nido's cards stay, and the
  // next question is for them.
  async function chooseWatching(who: number | null) {
    if (who === watching) return;
    setWatching(who);
    // Today's picks are for the whole family and stay; Ask Nido's cards stay too.
    if (!results || answering !== null || today) return;
    await search(undefined, filters, who);
  }

  // Every search loads where its cards will be, so that is what comes into view: on a phone the
  // chips and the filters can fill the screen above it.
  useEffect(() => {
    if (busy !== null) loadingLine.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [busy]);

  // Changing the order often keeps the same card on top (the newest is often the best match too),
  // so the list blinks to show the press did something.
  const reordered = useRef(false);
  useEffect(() => {
    if (!reordered.current) {
      reordered.current = true;
      return;
    }
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    picksList.current?.animate?.([{ opacity: 0.25 }, { opacity: 1 }], { duration: 250, easing: "ease-out" });
  }, [order, sinkSeen]);

  function pressChip(chip: QuickChip) {
    if (chip.kind === "ask") void chat(undefined, chip.question);
    else void quick(chip.toggle);
  }

  async function chat(e?: Event, text = message) {
    e?.preventDefault();
    const ask = text.trim();
    if (!ask || busy !== null) return;
    setAsking(ask);
    setMessage("");
    askInput.current?.blur();
    const asked = watching;
    // The question and the filters are one search: Nido starts from what the filters say.
    const reply = await run(
      "chat",
      () => api.chat(ask, session.current, asked === null ? undefined : [asked], searchPayload(filters)),
      (problem) => setFailedAsk({ question: ask, problem }),
    );
    if (!reply) return;
    session.current = reply.session_id;
    setQuota((q) => ({ ...q, chat: reply.quota }));
    // The answer is its cards. Nido's words are not shown, so an answer without cards failed.
    if (!reply.results) {
      setFailedAsk({ question: ask, problem: t.finder.noAnswer });
      return;
    }
    acted.current = true;
    setToday(false);
    setResults(reply.results);
    setJudgedFor(asked);
    setAnswer({
      question: ask,
      logId: reply.log_id,
      fromFilters: reply.from_filters ?? false,
      note: reply.note,
    });
  }

  const chips = useMemo(
    () => quickChips(profile, marks.values(), kind, config.chat_enabled, viewerAges),
    [profile, marks, kind, config.chat_enabled, watching],
  );
  // The lowest stop sends no minimum (unrated shorts stay in), so it reads as "Any".
  const scoreText = minImdb !== SCORE_STOPS[0] ? `${minImdb}+` : t.finder.any;
  const serviceNames = Object.fromEntries(config.services.map((s) => [s.key, s.name]));
  const multiRegion = (results?.regions?.length ?? 0) > 1;
  const nearMisses = results?.near_misses ?? [];
  const byName = results?.by_name ?? false;
  const nameMisses = results?.name_misses ?? [];

  const ranked = results ? (results.results.length > 0 ? results.results : nearMisses) : [];
  const isSeen = (r: TitleResult) => marks.get(`${r.media_type}:${r.tmdb_id}`)?.seen ?? false;
  // Ordered when results arrive or the toggle flips, not on every mark: a card the family just
  // marked as seen stays put instead of jumping away under their finger.
  const card = (r: TitleResult) => (
    <TitleCard
      key={`${r.media_type}:${r.tmdb_id}`}
      result={r}
      services={profile.services}
      showRegion={multiRegion}
      saved={savedKeys.has(`${r.media_type}:${r.tmdb_id}`)}
      onToggleSave={onToggleSave}
      mark={marks.get(`${r.media_type}:${r.tmdb_id}`) ?? null}
      youngest={Math.min(...profile.children_ages)}
      watchingYoungest={youngestOf(watchingAges(profile, judgedFor))}
      onMark={(change) => onMark(r, change)}
    />
  );
  const { picks, sunk } = useMemo(() => {
    // Matches for a name come closest first; newest first would bury the title asked for.
    const sorted = order === "newest" && !byName ? newestFirst(ranked) : ranked;
    const ordered = sinkSeen ? seenLast(sorted, isSeen) : sorted;
    return { picks: ordered, sunk: sinkSeen ? ranked.filter(isSeen).length : 0 };
  }, [results, sinkSeen, order]);
  const anySeen = picks.some(isSeen);
  // What is loading where the cards go: a question, a filter search, or the first load of today's picks.
  const loading = busy ?? (!results && todayLoading ? "today" : null);
  const firstSunk = picks.length - sunk;
  const left = (k: QuotaKind) => {
    const q = quota[k];
    return q && q.limit !== null ? Math.max(0, q.limit - q.used) : null;
  };
  const noAsksLeft = left("chat") === 0;
  // Owner families have no limit and always see what they used; the rest only when few are left.
  const shownQuotas = QUOTA_KINDS.filter((k) => {
    const q = quota[k];
    if (!q) return false;
    return q.limit === null ? q.used > 0 : left(k)! <= LOW_QUOTA[k];
  });

  return (
    <div class="finder">
      <section class="ask-panel" aria-label={config.chat_enabled ? t.finder.askLabel : t.finder.findLabel}>
        <div>
          <h1 class="ask-title">{t.finder.title}</h1>
          <p class="ask-for muted">{familyLine(profile, serviceNames, watching)}</p>
        </div>
        {profile.children_ages.length > 1 && (
          <div class="watching">
            <span class="filter-label" id="watching-label">
              {t.finder.watching}
            </span>
            <div class="segmented segmented-small" role="group" aria-labelledby="watching-label">
              {[null, ...profile.children_ages.map((_, i) => i)].map((who) => {
                return (
                  <button
                    key={who ?? "all"}
                    type="button"
                    aria-pressed={watching === who}
                    class={watching === who ? "active" : ""}
                    disabled={busy !== null}
                    onClick={() => chooseWatching(who)}
                  >
                    {who === null ? t.finder.wholeFamily : childLabel(profile, who)}
                  </button>
                );
              })}
            </div>
          </div>
        )}
        {config.chat_enabled && (
          <form class="ask" onSubmit={(e) => chat(e)}>
            <Icon name="search" />
            <input
              ref={askInput}
              value={message}
              onInput={(e) => setMessage(e.currentTarget.value)}
              placeholder={
                busy === "chat"
                  ? t.finder.waitAnswer
                  : noAsksLeft
                    ? t.finder.noAsksLeft
                    : answering !== null
                      ? t.finder.followUp
                      : t.finder.placeholder
              }
              disabled={busy === "chat" || noAsksLeft}
              maxLength={2000}
              aria-label={t.finder.message}
            />
            <button
              class="btn btn-primary"
              type="submit"
              disabled={busy !== null || noAsksLeft || !message.trim()}
            >
              {t.finder.ask}
            </button>
          </form>
        )}
        {shownQuotas.length > 0 && (
          <div class="quota-tags" role="status">
            {shownQuotas.map((k) => (
              <span
                key={k}
                class={
                  left(k) === null
                    ? "quota-tag quota-free"
                    : left(k) === 0
                      ? "quota-tag quota-out"
                      : "quota-tag"
                }
              >
                <Icon name={k === "chat" ? "bot" : "search"} />
                {left(k) === null ? (
                  <span>
                    <strong>{fmt(t.quota.usedToday, { count: plural(quota[k]!.used, t.quota[k]) })}</strong>
                  </span>
                ) : left(k) === 0 ? (
                  <span>
                    <strong>{k === "chat" ? t.quota.noneLeftChat : t.quota.noneLeftSearch}</strong> {t.quota.comeBack}
                  </span>
                ) : (
                  <span>
                    <strong>{fmt(t.quota.left, { count: plural(left(k)!, t.quota[k]) })}</strong> {t.quota.leftAfter}
                  </span>
                )}
              </span>
            ))}
          </div>
        )}
        <div class="quick" role="group" aria-label={t.finder.quickFilters}>
          {chips.map((c) => {
            const on = c.kind === "filter" && c.on(filters);
            return (
              <button
                key={c.id}
                type="button"
                class={on ? "chip-btn chip-on" : c.kind === "ask" ? "chip-btn chip-ask" : "chip-btn"}
                aria-pressed={c.kind === "filter" ? on : undefined}
                disabled={busy !== null}
                title={c.kind === "ask" ? fmt(t.finder.askChipTitle, { question: c.question }) : undefined}
                onClick={() => pressChip(c)}
              >
                {c.kind === "ask" && <Icon name={c.icon} />}
                {c.label}
              </button>
            );
          })}
          {!isDefault(filters, base) && (
            <button type="button" class="chip-clear" disabled={busy !== null} onClick={clear}>
              <Icon name="x" />
              {t.finder.clearFilters}
            </button>
          )}
        </div>
      </section>

      <details class="more-filters" open={!config.chat_enabled}>
        <summary>
          <Icon name="chevron-down" />
          {t.finder.moreFilters}
        </summary>
        <form class="filters" onSubmit={search} aria-label={t.finder.filters}>
          <div class="filters-grid">
            <div class="filter-field">
              <span class="filter-label" id="filter-type">
                {t.finder.type}
              </span>
              <div class="segmented segmented-small" role="group" aria-labelledby="filter-type">
                {KINDS().map((k) => (
                  <button
                    key={k.value}
                    type="button"
                    aria-pressed={kind === k.value}
                    class={kind === k.value ? "active" : ""}
                    onClick={() => setFilters(withKind(filters, k.value, base.runtime))}
                  >
                    {k.label}
                  </button>
                ))}
              </div>
            </div>
            <label class="filter-field">
              <span class="filter-label">{t.finder.released}</span>
              <select value={since} onChange={(e) => set({ since: e.currentTarget.value })}>
                {SINCE_OPTIONS().map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
            <RangeSlider
              id="filter-length"
              label={t.finder.length}
              lowLabel={t.finder.minLength}
              highLabel={t.finder.maxLength}
              stops={RANGE_STOPS}
              low={minRuntime}
              high={runtime}
              valueText={rangeLabel(minRuntime, runtime)}
              tick={lengthTick}
              onChange={(lo, hi) => setFilters(withLength({ ...filters, minRuntime: lo ?? 0 }, hi))}
            />
            <StopSlider
              id="filter-score"
              fill="above"
              label={t.finder.minScore}
              stops={SCORE_STOPS}
              value={minImdb}
              valueText={scoreText}
              tick={scoreTick}
              onChange={(v) => set({ minImdb: v })}
            />
          </div>
          <fieldset class="filter-field filter-genres">
            <legend class="filter-label">{t.finder.genres}</legend>
            <p class="filter-hint" id="genre-hint">
              {t.finder.genreHintBefore}{" "}
              <span class="genre-key genre-key-include" aria-hidden="true">+</span>
              {t.finder.genreHintMiddle}{" "}
              <span class="genre-key genre-key-exclude" aria-hidden="true">−</span>
              {t.finder.genreHintAfter}
            </p>
            <div class="chips chips-small">
              {genresFor(kind === "tv" ? "tv" : "movie").map((g) => {
                const state = genreState(filters, g);
                return (
                  <button
                    key={g}
                    type="button"
                    class={`chip genre-chip genre-${state}`}
                    aria-label={`${genreLabel(g)}: ${genreStateText(state)}`}
                    aria-describedby="genre-hint"
                    onClick={() => setFilters(cycleGenre(filters, g))}
                  >
                    {state !== "off" && <Icon name={state === "include" ? "plus" : "minus"} />}
                    {genreLabel(g)}
                  </button>
                );
              })}
            </div>
            {applicable(filters).length > 1 && (
              <div class="genre-match">
                <span id="genre-match-label">{t.finder.titlesNeed}</span>
                <div class="segmented segmented-small segmented-blue" role="group" aria-labelledby="genre-match-label">
                  {[
                    { all: false, label: t.finder.anyOfThem },
                    { all: true, label: t.finder.allOfThem },
                  ].map((o) => (
                    <button
                      key={o.label}
                      type="button"
                      aria-pressed={filters.matchAll === o.all}
                      class={filters.matchAll === o.all ? "active" : ""}
                      onClick={() => set({ matchAll: o.all })}
                    >
                      {o.label}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </fieldset>
          <div class="filters-actions">
            {!isDefault(filters, base) && (
              <button class="btn" type="button" disabled={busy !== null} onClick={clear}>
                {t.finder.clearFilters}
              </button>
            )}
            <button class="btn btn-primary" type="submit" disabled={busy !== null}>
              {t.finder.showPicks}
            </button>
          </div>
        </form>
      </details>

      {error && (
        <p class="error" role="alert">
          {error}
        </p>
      )}

      {failedAsk && (
        <div class="ask-failed" role="alert">
          <strong>{t.finder.couldNotAnswer}</strong>
          <p>{failedAsk.problem}</p>
          {!noAsksLeft && (
            <button
              type="button"
              class="btn btn-small"
              disabled={busy !== null}
              onClick={() => chat(undefined, failedAsk.question)}
            >
              <Icon name="refresh" />
              {t.finder.tryAgain}
            </button>
          )}
        </div>
      )}

      {/* Every search loads here, where its cards will be: one spinner, and the shape of the cards. */}
      {loading && (
        <section class="results" aria-labelledby="picks-title" aria-busy="true">
          <header class="results-head">
            <h2 id="picks-title">{loading === "today" ? t.finder.today : t.finder.picks}</h2>
          </header>
          <p class="results-for results-loading muted" role="status" ref={loadingLine}>
            <Spinner />
            {loading === "today"
              ? t.finder.loadingToday
              : loading === "chat" && asking
                ? fmt(t.finder.askingFor, { question: asking })
                : t.finder.searching}
          </p>
          {Array.from({ length: SKELETON_CARDS }, (_, i) => (
            <SkeletonCard key={i} />
          ))}
        </section>
      )}

      {results && !loading && (
        <section class="results" aria-labelledby="picks-title">
          <header class="results-head">
            <h2 id="picks-title">
              {today ? t.finder.today : results.results.length > 0 ? t.finder.picks : t.finder.closest}
            </h2>
            <div class="results-tools">
              {picks.length > 1 && !byName && (
                <div class="segmented segmented-small" role="group" aria-label={t.finder.order}>
                  {(["newest", "rated"] as const).map((o) => (
                    <button
                      key={o}
                      type="button"
                      aria-pressed={order === o}
                      class={order === o ? "active" : ""}
                      onClick={() => chooseOrder(o)}
                    >
                      {o === "newest" ? t.finder.newest : t.finder.bestMatch}
                    </button>
                  ))}
                </div>
              )}
              {(anySeen || sunk > 0) && (
                <button
                  type="button"
                  class={sinkSeen ? "chip-btn chip-on" : "chip-btn"}
                  aria-pressed={sinkSeen}
                  onClick={toggleSinkSeen}
                >
                  <Icon name="eye" />
                  {t.finder.seenLast}
                </button>
              )}
              {picks.length > 0 && (
                <span class="muted">{plural(picks.length, t.finder.titles)}</span>
              )}
            </div>
          </header>
          {today && (
            <p class="results-for muted">
              <Icon name={isNight() ? "moon" : "sun"} />
              {t.finder.todayHint}
            </p>
          )}
          {answer && (
            <div class="results-answer">
              <p class="results-for muted">
                <Icon name="search" />
                {fmt(answer.fromFilters ? t.finder.fromFilters : t.finder.answering, { question: answer.question })}
              </p>
              <AnswerFeedback key={answer.logId} logId={answer.logId} />
            </div>
          )}
          {answer?.note && <p class="notice notice-warn">{answer.note}</p>}
          {estimating && (
            <p class="results-for results-loading muted" role="status">
              <Spinner />
              {t.finder.estimating}
            </p>
          )}
          {results.results.length === 0 && !estimating && (
            <p class="notice">
              {nearMisses.length > 0
                ? t.finder.nearMissNotice
                : t.finder.emptyNotice}
            </p>
          )}
          {nameMisses.length > 0 && (
            <details class="fold-section name-misses">
              <summary>
                <div class="name-misses-head">
                  <h3 class="section-title section-title-icon">
                    <Icon name="eye-off" /> {plural(nameMisses.length, t.finder.nameMisses)}
                  </h3>
                  <p class="muted">{t.finder.nameMissesBody}</p>
                </div>
                <span class="hidden-chev">
                  <Icon name="chevron-down" />
                </span>
              </summary>
              <div class="results-list">{nameMisses.map((r) => card(r))}</div>
            </details>
          )}
          <div class="results-list" ref={picksList}>
          {picks.map((r, i) => (
            <Fragment key={`${r.media_type}:${r.tmdb_id}`}>
              {sunk > 0 && i === firstSunk && (
                <p class="eyebrow seen-divider">{fmt(t.finder.alreadySeen, { n: sunk })}</p>
              )}
              {card(r)}
            </Fragment>
          ))}
          </div>
          <footer class="sources">
            <p class="eyebrow">{t.sources.title}</p>
            <dl class="sources-list">
              <div>
                <dt>{t.sources.titles}</dt>
                <dd>
                  <a href="https://www.themoviedb.org/" target="_blank" rel="noopener noreferrer">
                    TMDB
                  </a>
                </dd>
              </div>
              <div>
                <dt>{t.sources.whereToWatch}</dt>
                <dd>
                  <a href="https://www.justwatch.com/" target="_blank" rel="noopener noreferrer">
                    JustWatch
                  </a>
                </dd>
              </div>
              <div>
                <dt>{t.sources.ratings}</dt>
                <dd>{t.sources.ratingsSource}</dd>
              </div>
              {config.languages_enabled && (
                <div>
                  <dt>{t.sources.languages}</dt>
                  <dd>
                    <a href="https://www.movieofthenight.com/" target="_blank" rel="noopener noreferrer">
                      Streaming Availability API
                    </a>
                  </dd>
                </div>
              )}
            </dl>
            <p class="sources-note">{t.sources.disclaimer}</p>
          </footer>
        </section>
      )}
    </div>
  );
}
