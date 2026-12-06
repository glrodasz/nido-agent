import {
  type FindKind,
  genresFor,
  kindForLength,
  LENGTH_STOPS,
  nearestStop,
  releasedSince,
  SCORE_STOPS,
  searchKind,
  SHORT_MAX_MIN,
  withKind,
} from "./format";
import { fmt, genreLabel, t } from "../i18n";
import type { SearchFilters } from "./api";
import type { Profile, TitleMark } from "./types";

export interface Filters {
  // Shorts are movies of 40 minutes or less: a type of its own for the family, a movie search
  // with a runtime cap for the API.
  kind: FindKind;
  // Genres a title needs one of, and genres that rule a title out.
  genres: string[];
  excludeGenres: string[];
  // A title needs every included genre (a romantic comedy) instead of any one of them.
  matchAll: boolean;
  // Max length in minutes; null is any length.
  runtime: number | null;
  // Min length in minutes; 0 is no minimum. Find only: the profile has no minimum.
  minRuntime: number;
  // The lowest stop is the default and asks for no minimum.
  minImdb: number;
  // "Last N years" as a string for the select; "" is any time.
  since: string;
}

// Families want what is new: the filters start at five years back. A series counts while it
// still airs, so Bluey stays in even though it started in 2018.
export const DEFAULT_SINCE = "5";
export const DEFAULT_FILTERS: Filters = {
  kind: "movie",
  genres: [],
  excludeGenres: [],
  matchAll: false,
  runtime: null,
  // Movies start where Shorts end.
  minRuntime: SHORT_MAX_MIN,
  minImdb: SCORE_STOPS[0],
  since: DEFAULT_SINCE,
};

/** Where Find starts and what Clear filters goes back to. The profile's defaults go on last:
 * a default max length of 40 min or less starts on Shorts up to it, a longer one on Movies from
 * 40 min up to it. */
export function profileFilters(profile: Profile): Filters {
  const base = { ...DEFAULT_FILTERS, minImdb: profileScore(profile.min_imdb_rating) };
  const length = profileLength(profile.max_runtime_min);
  return withKind(base, kindForLength(length), length);
}

/** The profile's saved length as a slider stop; null is "Any". */
export const profileLength = (min: number | null) => nearestStop(LENGTH_STOPS, min);
/** The profile's saved score as a slider stop; the first stop is "Any". */
export const profileScore = (score: number | null) =>
  score === null ? SCORE_STOPS[0] : (nearestStop(SCORE_STOPS, score, "higher") ?? SCORE_STOPS[0]);

const sameSet = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x));

export const isDefault = (f: Filters, base: Filters = DEFAULT_FILTERS) =>
  f.kind === base.kind &&
  sameSet(f.genres, base.genres) &&
  sameSet(f.excludeGenres, base.excludeGenres) &&
  f.matchAll === base.matchAll &&
  f.runtime === base.runtime &&
  f.minRuntime === base.minRuntime &&
  f.minImdb === base.minImdb &&
  f.since === base.since;

export type GenreState = "off" | "include" | "exclude";

export const genreState = (f: Filters, g: string): GenreState =>
  f.genres.includes(g) ? "include" : f.excludeGenres.includes(g) ? "exclude" : "off";

/** Sets one genre's state; a genre is never both wanted and ruled out. */
export function withGenre(f: Filters, g: string, state: GenreState): Filters {
  return {
    ...f,
    genres: state === "include" ? [...f.genres.filter((x) => x !== g), g] : f.genres.filter((x) => x !== g),
    excludeGenres:
      state === "exclude"
        ? [...f.excludeGenres.filter((x) => x !== g), g]
        : f.excludeGenres.filter((x) => x !== g),
  };
}

const NEXT_GENRE_STATE: Record<GenreState, GenreState> = { off: "include", include: "exclude", exclude: "off" };

/** A genre chip in More filters steps through off → include (+) → exclude (−) → off. */
export const cycleGenre = (f: Filters, g: string): Filters => withGenre(f, g, NEXT_GENRE_STATE[genreState(f, g)]);

const WELL_RATED = 7;
const NEW_SINCE = "2";
// Little ones mostly watch shorts and series, so those chips lead for them.
const SHORTS_FIRST_UP_TO_AGE = 6;
const MAX_GENRE_CHIPS = 3;
const MAX_LIKE_CHIPS = 2;
// When the profile has no favourites: what most families reach for.
const FALLBACK_GENRES = ["Animation", "Family", "Comedy"];

/** A one-tap shortcut: either a filter toggle that runs the filter search, or a question for
 * Ask Nido. */
export type QuickChip =
  | { id: string; label: string; kind: "filter"; on: (f: Filters) => boolean; toggle: (f: Filters) => Filters }
  | { id: string; label: string; kind: "ask"; question: string; icon: "repeat" | "smile" };

const genreChip = (g: string): QuickChip => ({
  id: `genre:${g}`,
  label: genreLabel(g === "Science Fiction" ? "Sci-fi" : g),
  kind: "filter",
  on: (f) => f.genres.includes(g),
  toggle: (f) => withGenre(f, g, f.genres.includes(g) ? "off" : "include"),
});

/** A type chip switched off goes back to where Find starts; the Shorts chip of a family that
 * starts on Shorts goes to Movies. */
const typeOff = (f: Filters, base: Filters, chip: FindKind): Filters =>
  withKind(f, base.kind === chip ? "movie" : base.kind, base.runtime);

const typeChips = (base: Filters): QuickChip[] => [
  {
    id: "shorts",
    label: t.quick.shorts,
    kind: "filter",
    on: (f) => f.kind === "short",
    toggle: (f) => (f.kind === "short" ? typeOff(f, base, "short") : withKind(f, "short", base.runtime)),
  },
  {
    id: "series",
    label: t.quick.series,
    kind: "filter",
    on: (f) => f.kind === "tv",
    toggle: (f) => (f.kind === "tv" ? typeOff(f, base, "tv") : withKind(f, "tv")),
  },
];

const newChip = (): QuickChip => ({
  id: "new",
  label: t.quick.new,
  kind: "filter",
  on: (f) => f.since === NEW_SINCE,
  toggle: (f) => ({ ...f, since: f.since === NEW_SINCE ? DEFAULT_SINCE : NEW_SINCE }),
});

/** Off goes back to the profile's score, or to "Any" when the profile already asks for 7. */
const wellRatedChip = (base: Filters): QuickChip => {
  const off = base.minImdb === WELL_RATED ? SCORE_STOPS[0] : base.minImdb;
  return {
    id: "rated",
    label: t.quick.wellRated,
    kind: "filter",
    on: (f) => f.minImdb === WELL_RATED,
    toggle: (f) => ({ ...f, minImdb: f.minImdb === WELL_RATED ? off : WELL_RATED }),
  };
};

/** Titles the family keeps coming back to, newest mark first: On repeat, then "Our kid liked
 * it". Hidden and disliked titles never seed a suggestion. */
export function favouriteTitles(marks: Iterable<TitleMark>): TitleMark[] {
  const fit = [...marks].filter(
    (m) =>
      !m.ban_active && !m.disliked_adults && !m.disliked_child && (m.rewatch || m.liked_child),
  );
  const newest = (a: TitleMark, b: TitleMark) => b.updated_at.localeCompare(a.updated_at);
  return [...fit.filter((m) => m.rewatch).sort(newest), ...fit.filter((m) => !m.rewatch).sort(newest)];
}

/** The quick chips for this family: type chips (Shorts first for little ones), New, Well rated,
 * their favourite genres for the chosen type, and "Like …" questions from the titles they love. */
export function quickChips(
  profile: Profile,
  marks: Iterable<TitleMark>,
  kind: FindKind,
  canAsk: boolean,
  // Ages of whoever watches now; the whole family when left out.
  ages: number[] = profile.children_ages,
): QuickChip[] {
  const youngest = ages.length ? Math.min(...ages) : null;
  const base = profileFilters(profile);
  const types = typeChips(base);
  if (youngest === null || youngest > SHORTS_FIRST_UP_TO_AGE) types.reverse();
  const offered = genresFor(kind === "tv" ? "tv" : "movie");
  const favourites = profile.preferred_genres.length ? profile.preferred_genres : FALLBACK_GENRES;
  const genres = favourites.filter((g) => offered.includes(g)).slice(0, MAX_GENRE_CHIPS);
  const likes: QuickChip[] = canAsk
    ? favouriteTitles(marks)
        .slice(0, MAX_LIKE_CHIPS)
        .map((m) => ({
          id: `like:${m.key}`,
          label: fmt(t.quick.like, { title: m.name }),
          kind: "ask",
          icon: m.rewatch ? "repeat" : "smile",
          question: fmt(t.quick.likeQuestion, { title: m.name }),
        }))
    : [];
  return [...types, newChip(), wellRatedChip(base), ...genres.map(genreChip), ...likes];
}

/** The picked genres that exist for the chosen type: a genre picked for movies stays picked
 * when switching to series, but only filters the type that has it. */
export const applicable = (f: Filters, genres: string[] = f.genres) => {
  const offered = genresFor(f.kind === "tv" ? "tv" : "movie");
  return genres.filter((g) => offered.includes(g));
};

/** The filters as the server takes them, for a filter search and as where an Ask Nido question
 * starts from. Both length limits and the score are always sent, null for "any", so the sliders
 * win over the profile's defaults they started from. */
export function searchPayload(f: Filters, today: Date = new Date()): SearchFilters {
  const { media_type, max_runtime_min, min_runtime_min } = searchKind(f.kind, f.runtime, f.minRuntime);
  const genres = applicable(f);
  const excluded = applicable(f, f.excludeGenres);
  return {
    media_type,
    max_runtime_min: max_runtime_min ?? null,
    min_runtime_min,
    genres: genres.length ? genres : undefined,
    exclude_genres: excluded.length ? excluded : undefined,
    match_all_genres: f.matchAll && genres.length > 1 ? true : undefined,
    min_imdb_rating: f.minImdb > SCORE_STOPS[0] ? f.minImdb : null,
    released_since: releasedSince(f.since ? Number(f.since) : null, today),
  };
}
