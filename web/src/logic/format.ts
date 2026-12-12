import { fmt, formatNumber, intlLocale, plural, t } from "../i18n";
import type { Access, Ban, MediaType, Offer, Profile, TitleMark, WatchlistItem } from "./types";

const DAY_MS = 86_400_000;

/** "today", "1 day ago", "12 days ago": how fresh a sourced value is. */
export function verifiedAgo(iso: string, now: Date = new Date()): string {
  const days = Math.floor((now.getTime() - new Date(iso).getTime()) / DAY_MS);
  if (!Number.isFinite(days) || days <= 0) return t.ago.today;
  return plural(days, t.ago.days);
}

/** Night runs from 19:00 to 05:59 on the viewer's clock, when Today's picks show a moon. */
export function isNight(now: Date = new Date()): boolean {
  const hour = now.getHours();
  return hour >= 19 || hour < 6;
}

export function accessLabel(access: Access): string {
  return t.access[access] ?? access;
}

export function isIncluded(offer: Offer, services: string[]): boolean {
  return (
    (offer.access === "subscription" || offer.access === "ads") &&
    offer.service !== null &&
    services.includes(offer.service)
  );
}

// Brand colours for the supported services (keys from src/nido/catalog.py), picked so the
// label text stays readable on them.
const BRAND: Record<string, { bg: string; fg: string }> = {
  netflix: { bg: "#e50914", fg: "#ffffff" },
  disney_plus: { bg: "#113ccf", fg: "#ffffff" },
  hbo_max: { bg: "#5b2bd6", fg: "#ffffff" },
  prime_video: { bg: "#0f79af", fg: "#ffffff" },
  apple_tv_plus: { bg: "#000000", fg: "#ffffff" },
};

export function serviceBrand(service: string | null): { bg: string; fg: string } | null {
  return (service && BRAND[service]) || null;
}

// Which of the family's services the card leads with when a title is on several of them.
export const SERVICE_PRIORITY = ["netflix", "disney_plus", "prime_video", "hbo_max", "apple_tv_plus"];

// Short names for the buttons; TMDB's provider names run long ("Amazon Prime Video").
const SERVICE_NAMES: Record<string, string> = {
  netflix: "Netflix",
  disney_plus: "Disney+",
  hbo_max: "HBO Max",
  prime_video: "Prime Video",
  apple_tv_plus: "Apple TV+",
};

export function serviceName(offer: Offer): string {
  return (offer.service && SERVICE_NAMES[offer.service]) || offer.provider;
}

/** Offers the family already pays for first (in SERVICE_PRIORITY order), then the rest; one row per provider and access. */
export function sortOffers(offers: Offer[], services: string[]): Offer[] {
  const seen = new Set<string>();
  const unique = offers.filter((o) => {
    const key = `${o.region}|${o.provider}|${o.access}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  const rank = (o: Offer) => (isIncluded(o, services) ? 0 : o.access === "addon" ? 1 : 2);
  const priority = (o: Offer) => {
    const i = isIncluded(o, services) ? SERVICE_PRIORITY.indexOf(o.service ?? "") : -1;
    return i === -1 ? SERVICE_PRIORITY.length : i;
  };
  return unique.sort(
    (a, b) => rank(a) - rank(b) || priority(a) - priority(b) || a.provider.localeCompare(b.provider),
  );
}

export function categoryLabel(category: string): string {
  return t.categories[category] ?? category.replaceAll("_", " ");
}

export function formatVotes(votes: number | null): string {
  if (votes === null) return "";
  if (votes >= 1_000_000) {
    const n = formatNumber(votes / 1_000_000, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    return fmt(t.card.votesM, { n });
  }
  if (votes >= 1_000) return fmt(t.card.votesK, { n: Math.round(votes / 1_000) });
  return fmt(t.card.votes, { n: votes });
}

// From this age on a child counts as an adult: no age rating limits them (server ADULT_AGE).
export const ADULT_AGE = 18;

/** "4 years", "Under 1", or "Adult · 18+" for the age stepper. */
export function ageLabel(age: number): string {
  if (age >= ADULT_AGE) return fmt(t.ages.adult, { n: ADULT_AGE });
  if (age === 0) return t.ages.underOne;
  return plural(age, t.ages.years);
}

const shortAge = (age: number) => (age >= ADULT_AGE ? `${ADULT_AGE}+` : String(age));

/** One child as the "Who's watching" picker shows them: "Leo · 9", or "9-year-old" unnamed. */
export function childLabel(profile: Profile, index: number): string {
  const age = profile.children_ages[index];
  const name = profile.children_names?.[index]?.trim();
  if (name) return `${name} · ${shortAge(age)}`;
  if (age >= ADULT_AGE) return t.ages.adultChild;
  return age === 0 ? t.ages.baby : fmt(t.ages.yearOld, { n: age });
}

/** The ages of whoever watches: one child by position, or everyone (null). */
export function watchingAges(profile: Profile, watching: number | null): number[] {
  const age = watching === null ? undefined : profile.children_ages[watching];
  return age === undefined ? profile.children_ages : [age];
}

/** The age that sets the limits: the youngest of whoever watches. */
export function youngestOf(ages: number[]): number {
  return ages.length ? Math.min(...ages) : 0;
}

/** "se, no" -> ["SE", "NO"]; null when any entry is not a two-letter code. */
export function parseRegions(text: string): string[] | null {
  const parts = text.split(/[\s,]+/).filter(Boolean).map((r) => r.toUpperCase());
  if (parts.length === 0) return null;
  return parts.every((r) => /^[A-Z]{2}$/.test(r)) ? [...new Set(parts)] : null;
}

export const EMPTY_PROFILE: Profile = {
  children_ages: [],
  children_names: [],
  regions: ["SE"],
  services: [],
  preferred_genres: [],
  avoid_categories: [],
  max_runtime_min: null,
  min_imdb_rating: null,
};

// TMDB genre names the profile and filters offer (discover uses TMDB's own names). Series
// genres are compound ("Action & Adventure", "Sci-Fi & Fantasy"); the server
// matches each name to either half. A few exist for one type only, so Find shows only those
// that can filter the chosen type. Left out as too violent or off-topic for a family
// app: Crime, Horror, Thriller, War, News, Soap, Talk, TV Movie.
const BOTH: MediaType[] = ["movie", "tv"];
export const GENRE_TYPES: Record<string, MediaType[]> = {
  Action: BOTH,
  Adventure: BOTH,
  Animation: BOTH,
  Comedy: BOTH,
  Documentary: BOTH,
  Drama: BOTH,
  Family: BOTH,
  Fantasy: BOTH,
  History: ["movie"],
  Kids: ["tv"],
  Music: ["movie"],
  Mystery: BOTH,
  Reality: ["tv"],
  Romance: ["movie"],
  "Science Fiction": BOTH,
  Western: BOTH,
};
export const GENRES = Object.keys(GENRE_TYPES);

/** The genres that can filter one media type. */
export function genresFor(mediaType: MediaType): string[] {
  return GENRES.filter((g) => GENRE_TYPES[g].includes(mediaType));
}

// Where an age range starts: 0-6, 7-9, 10-12, 13-15, 16-17 (server.AGE_RANGE_STARTS). At 18 a
// child counts as an adult, so an age ban lifts at 17 at the latest.
const AGE_RANGE_STARTS = [7, 10, 13, 16];
export const MAX_CHILD_AGE = 17;

/** Default age at which an age-range ban lifts: the title's baseline when it is above the
 * youngest child, else the start of the next age range. Mirrors server.default_ban_until. */
export function defaultBanUntil(youngest: number, baselineAge: number | null): number {
  if (baselineAge !== null && baselineAge > youngest) return Math.min(baselineAge, MAX_CHILD_AGE);
  return AGE_RANGE_STARTS.find((a) => a > youngest) ?? MAX_CHILD_AGE;
}

export function banLabel(ban: Ban, active: boolean): string {
  if (ban.scope === "always") return t.ban.always;
  return fmt(active ? t.ban.until : t.ban.lifted, { age: ban.until_age ?? "" });
}

export type HiddenReason = "always" | "age" | "disliked" | "lifted";

export interface HiddenGroup {
  reason: HiddenReason;
  marks: TitleMark[];
}

/** The titles Nido leaves out, grouped by why, plus the age bans that already lifted (kept so
 * the family can review them). A title with a ban sits under the ban; its dislike takes over
 * once the ban is cleared. Titles hidden until an age come first, youngest age first: those are
 * the ones that come back by themselves, so the ones worth a look as the children grow. */
export function hiddenGroups(marks: TitleMark[]): HiddenGroup[] {
  const reasonOf = (m: TitleMark): HiddenReason | null => {
    if (m.ban) return !m.ban_active ? "lifted" : m.ban.scope === "always" ? "always" : "age";
    return m.disliked_adults || m.disliked_child ? "disliked" : null;
  };
  const untilAge = (m: TitleMark) => m.ban?.until_age ?? 0;
  return (["age", "always", "disliked", "lifted"] as const)
    .map((reason) => {
      const group = marks.filter((m) => reasonOf(m) === reason);
      if (reason === "age") group.sort((a, b) => untilAge(a) - untilAge(b));
      return { reason, marks: group };
    })
    .filter((g) => g.marks.length > 0);
}

/** What the family has seen and has in no other list: not on repeat and not among the titles
 * Nido leaves out. The last one marked seen comes first; a mark from before that day was kept
 * goes by when it last changed. */
export function seenTitles(marks: TitleMark[]): TitleMark[] {
  const listed = new Set(hiddenGroups(marks).flatMap((g) => g.marks.map((m) => m.key)));
  const when = (m: TitleMark) => m.seen_at ?? m.updated_at;
  return marks
    .filter((m) => m.seen && !m.rewatch && !listed.has(m.key))
    .sort((a, b) => when(b).localeCompare(when(a)));
}

/** What the family saved to watch and has not seen yet, the last one added first. */
export function toWatchItems(items: WatchlistItem[], marks: TitleMark[]): WatchlistItem[] {
  const seen = new Set(marks.filter((m) => m.seen).map((m) => m.key));
  return items
    .filter((i) => !seen.has(`${i.title.media_type}:${i.title.tmdb_id}`))
    .sort((a, b) => b.added_at.localeCompare(a.added_at));
}

/** What the kids ask for again, the last one put on repeat first; a mark from before that day
 * was kept goes by the day it was seen, or by when it last changed. A hidden title stays out of
 * every list that suggests what to put on. */
export function onRepeatTitles(marks: TitleMark[]): TitleMark[] {
  const when = (m: TitleMark) => m.rewatch_at ?? m.seen_at ?? m.updated_at;
  return marks
    .filter((m) => m.rewatch && !m.ban_active)
    .sort((a, b) => when(b).localeCompare(when(a)));
}

/** How many titles a list of the Watchlist tab shows at once. */
export const LIST_PAGE_SIZE = 10;

export interface ListPage<T> {
  rows: T[];
  // Zero-based, pulled back to the last page when the list got shorter under it.
  page: number;
  pages: number;
  // One-based positions of the first and last row shown, for "11–20 of 23".
  from: number;
  to: number;
}

/** One page of a list. A list that fits in a page has a single one, so it needs no pager. */
export function listPage<T>(items: T[], page: number, size = LIST_PAGE_SIZE): ListPage<T> {
  const pages = Math.max(1, Math.ceil(items.length / size));
  const at = Math.min(Math.max(0, page), pages - 1);
  const rows = items.slice(at * size, (at + 1) * size);
  return { rows, page: at, pages, from: rows.length ? at * size + 1 : 0, to: at * size + rows.length };
}

/** "Dec 3", with the year once it is not this one. */
export function seenDate(iso: string, now: Date = new Date()): string {
  const date = new Date(iso);
  return date.toLocaleDateString(intlLocale(), {
    day: "numeric",
    month: "short",
    ...(date.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
}

export type VerdictLevel = "fit" | "grown-up" | "later" | "settings";

export interface Verdict {
  level: VerdictLevel;
  label: string;
}

// An age miss this many years or fewer above the youngest reads as "watch it together".
const GROWN_UP_GAP = 3;

/** One plain verdict per title, from the profile rules it breaks: everyone, together with a
 * grown-up, after bedtime, or outside the family's other settings (runtime, IMDb). */
export function verdictFor(
  misses: string[],
  baselineAge: number | null,
  youngest: number,
): Verdict {
  if (misses.length === 0) return { level: "fit", label: t.verdict.fit };
  if (baselineAge !== null && baselineAge > youngest) {
    return baselineAge - youngest <= GROWN_UP_GAP
      ? { level: "grown-up", label: t.verdict.grownUp }
      : { level: "later", label: t.verdict.later };
  }
  return { level: "settings", label: t.verdict.settings };
}

function joinAnd(items: string[]): string {
  return items.length <= 1
    ? (items[0] ?? "")
    : `${items.slice(0, -1).join(", ")} ${t.family.and} ${items[items.length - 1]}`;
}

/** "For your 4-year-old · on Netflix and Disney+": who and where the picks are for. With one
 * child picked as watching, only that child: "For Leo, 9 · on Netflix". */
export function familyLine(
  profile: Profile,
  serviceNames: Record<string, string>,
  watching: number | null = null,
): string {
  const name = watching === null ? "" : (profile.children_names?.[watching]?.trim() ?? "");
  const ages = [...watchingAges(profile, watching)].sort((a, b) => a - b);
  const who =
    ages.length === 0
      ? t.family.forFamily
      : name
        ? fmt(t.family.forNamed, { name, age: shortAge(ages[0]) })
        : ages.length === 1
          ? ages[0] >= ADULT_AGE
            ? t.family.forAdult
            : fmt(t.family.forOne, { age: ages[0] })
          : fmt(t.family.forMany, { ages: joinAnd(ages.map(shortAge)) });
  const services = profile.services.map((s) => serviceNames[s] ?? s);
  return services.length ? fmt(t.family.on, { who, services: joinAnd(services) }) : who;
}

/** A stable hue per title, so a missing poster still gets its own colour. */
export function posterHue(tmdbId: number): number {
  return (tmdbId * 47) % 360;
}

/** The card's TMDB poster at the size the enlarged view needs; other URLs stay as they are. */
export function largePoster(url: string): string {
  return url.replace(/^(https:\/\/image\.tmdb\.org\/t\/p\/)w\d+\//, "$1w780/");
}

const YOUTUBE_ID = /^[A-Za-z0-9_-]{11}$/;

/** The trailer to play: the page's language first, then English; null when there is none. */
export function trailerFor(trailers: Record<string, string> | undefined, locale: string): string | null {
  for (const lang of [locale, "en"]) {
    const key = trailers?.[lang];
    if (key && YOUTUBE_ID.test(key)) return key;
  }
  return null;
}

/** Unseen titles first, seen ones after; the ranking order holds within each group. */
/** "2018–2026" for a series that aired after its first year, so "Newest" order reads right. */
export function yearSpan(r: {
  year: number | null;
  media_type: string;
  released_on?: string | null;
}): string | null {
  const latest = r.released_on ? Number(r.released_on.slice(0, 4)) : null;
  if (r.year == null) return latest ? String(latest) : null;
  return r.media_type === "tv" && latest && latest > r.year ? `${r.year}–${latest}` : String(r.year);
}

/** Newest first by release (series: latest episode); undated titles last, ranking kept on ties. */
export function newestFirst<T extends { released_on: string | null }>(items: T[]): T[] {
  return items
    .map((item, i) => ({ item, i }))
    .sort(
      (a, b) =>
        (b.item.released_on ?? "").localeCompare(a.item.released_on ?? "") || a.i - b.i,
    )
    .map(({ item }) => item);
}

/** First release year a "last N years" filter allows; null for any time. */
export function releasedSince(years: number | null, today: Date = new Date()): number | null {
  return years ? today.getFullYear() - years : null;
}

/** Shorts are movies of SHORT_MAX_MIN minutes or less. */
export const SHORT_MAX_MIN = 40;
export type FindKind = "movie" | "short" | "tv";

/** What a filter search asks for: Shorts is a movie search with a 40-minute cap, and a shorter
 * "Max length" the family typed still wins. A minimum length of 0 asks for none. */
export function searchKind(
  kind: FindKind,
  maxLength: number | null,
  minLength = 0,
): { media_type: "movie" | "tv"; max_runtime_min: number | undefined; min_runtime_min?: number } {
  const min = minLength > 0 ? { min_runtime_min: minLength } : {};
  if (kind === "short") {
    return {
      media_type: "movie",
      max_runtime_min: Math.min(maxLength ?? SHORT_MAX_MIN, SHORT_MAX_MIN),
      ...min,
    };
  }
  return { media_type: kind, max_runtime_min: maxLength ?? undefined, ...min };
}

type Lengths = { kind: FindKind; runtime: number | null; minRuntime?: number };

/** A minimum that would reach the new maximum goes back to none. */
const keepBelow = <F extends Lengths>(f: F): F =>
  f.minRuntime && f.runtime !== null && f.minRuntime >= f.runtime ? { ...f, minRuntime: 0 } : f;

/** The type a default max length stands for: 40 minutes or less means Shorts. */
export const kindForLength = (max: number | null): "movie" | "short" =>
  max !== null && max <= SHORT_MAX_MIN ? "short" : "movie";

/** Picking a type sets its length range, and the family's default max length goes on last, on
 * the type it belongs to: Movies run from 40 min up to a default above 40 (else Any), Shorts
 * from nothing up to a default of 40 or less (else 40). Series have no minimum and keep their
 * max, since for them it is the episode length. */
export function withKind<F extends Lengths>(f: F, kind: FindKind, defaultMax: number | null = null): F {
  if (kind === "tv") return { ...f, kind, minRuntime: 0 };
  const own = kindForLength(defaultMax) === kind ? defaultMax : null;
  return kind === "short"
    ? { ...f, kind, minRuntime: 0, runtime: own ?? SHORT_MAX_MIN }
    : { ...f, kind, minRuntime: SHORT_MAX_MIN, runtime: own };
}

/** Moving the slider sets the type: 40 min or less is a short, anything longer a movie. */
export function withLength<F extends Lengths>(f: F, runtime: number | null): F {
  if (f.kind === "tv") return keepBelow({ ...f, runtime });
  const short = runtime !== null && runtime <= SHORT_MAX_MIN;
  return keepBelow({ ...f, runtime, kind: short ? "short" : "movie" });
}

/** Max length slider stops in minutes; null is "Any" (the default, last stop). */
export const LENGTH_STOPS: (number | null)[] = [10, 30, 40, 60, 120, null];
/** Find's length range: 0 (no minimum) first, "Any" (no maximum) last. */
export const RANGE_STOPS: (number | null)[] = [0, ...LENGTH_STOPS];
/** Min IMDb score slider stops. The first is the default and adds no minimum, so titles without
 * an IMDb score (common for shorts and specials) still show. */
export const SCORE_STOPS = [4, 6, 7, 8, 9];

/** The stop closest to a saved value (profiles saved before the sliders hold any number);
 * null stays null, the "Any" end. On a tie the stricter stop wins: the lower one for a length
 * limit, the higher one for a minimum score. */
export function nearestStop(
  stops: (number | null)[],
  value: number | null,
  stricter: "lower" | "higher" = "lower",
): number | null {
  if (value === null) return null;
  let best: number | null = null;
  for (const s of stops) {
    if (s === null) continue;
    const d = Math.abs(s - value);
    const bestD = best === null ? Infinity : Math.abs(best - value);
    const tieWins = d === bestD && best !== null && (stricter === "higher" ? s > best : s < best);
    if (d < bestD || tieWins) best = s;
  }
  return best;
}

/** Score slider ticks: the first stop reads "Any" (the server still drops anything IMDb scores
 * below 4, see ranking.IMDB_FLOOR). */
export const scoreTick = (stop: number) => (stop === SCORE_STOPS[0] ? t.finder.any : String(stop));

/** "10 min", "1h", "2h", "Any". */
export function lengthLabel(min: number | null): string {
  if (min === null) return t.finder.any;
  return min >= 60 && min % 60 === 0 ? `${min / 60}h` : fmt(t.card.minutes, { n: min });
}

/** The length range read out: "Any", "Up to 2h", "From 30 min", "30 min – 2h". */
export function rangeLabel(min: number, max: number | null): string {
  if (!min) return max === null ? t.finder.any : fmt(t.finder.upTo, { length: lengthLabel(max) });
  if (max === null) return fmt(t.finder.from, { length: lengthLabel(min) });
  return `${lengthLabel(min)} – ${lengthLabel(max)}`;
}

/** Max length slider ticks: "Any", "10", "30", "1h". */
export const lengthTick = (min: number | null) =>
  min === null ? t.finder.any : min >= 60 ? `${min / 60}h` : String(min);

export function seenLast<T>(items: T[], isSeen: (item: T) => boolean): T[] {
  return [...items.filter((i) => !isSeen(i)), ...items.filter(isSeen)];
}
