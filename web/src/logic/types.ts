// Shapes returned by the Python API (src/nido/server.py, agent/tools.py `_present`).

export type MediaType = "movie" | "tv";
export type Access = "subscription" | "ads" | "rent" | "buy" | "addon";

export interface Profile {
  // 18 means an adult child (18+): no age limits of their own.
  children_ages: number[];
  // Optional nicknames aligned with children_ages ("" for none); never sent to the model.
  children_names?: string[];
  regions: string[];
  services: string[];
  preferred_genres: string[];
  avoid_categories: string[];
  max_runtime_min: number | null;
  min_imdb_rating: number | null;
  // Preferred languages, most wanted first: highlighted in a card's audio and subtitles.
  audio_languages?: string[];
  subtitle_languages?: string[];
}

export interface Offer {
  region: string;
  provider: string;
  service: string | null;
  access: Access;
  link: string | null;
  source: string;
  verified_at: string;
}

/** Audio and subtitle languages of one service in one region (Streaming Availability API). */
export interface ServiceLanguages {
  service: string | null;
  name: string;
  // ISO 639-2 codes, with a region when the API names one ("spa-419").
  audios: string[];
  subtitles: string[];
}

export interface RegionLanguages {
  region: string;
  services: ServiceLanguages[];
  // Set when the region could not be read: today's lookups are spent, or the API failed.
  status?: "over_limit" | "unavailable";
}

export interface TitleLanguages {
  // False when the server has no key: the card shows nothing about languages.
  enabled: boolean;
  regions: RegionLanguages[];
}

export interface Classification {
  value: string;
  issuer: string;
  country: string;
  source: string;
}

export interface TitleResult {
  // In the page's language, English where TMDB has no translation.
  title: string;
  // The original (or English) title, shown small under `title` when it differs; missing on
  // cards built before titles were translated.
  original_title?: string | null;
  media_type: MediaType;
  tmdb_id: number;
  imdb_id: string | null;
  year: number | null;
  // ISO date of the movie's release or the series' latest episode; what "Newest" sorts by.
  released_on: string | null;
  runtime_min: number | null;
  genres: string[];
  synopsis: string;
  poster_url: string | null;
  // YouTube trailer ids by language (es, en, pt); missing on cards saved before trailers existed.
  trailers?: Record<string, string>;
  imdb: {
    score: number;
    votes: number | null;
    source: string;
    url: string | null;
    retrieved_at: string;
  } | null;
  age_baseline: string | null;
  // The baseline's age alone, to default an age-range ban.
  age_baseline_min: number | null;
  official_classifications: Classification[];
  where_to_watch: Offer[];
  included_in_subscriptions: boolean;
  why: string[];
  cautions: string[];
  // Family profile rules a near miss breaks; empty for real results.
  misses: string[];
  // The family's own marks on this title, attached by the server; null when unmarked.
  mark?: TitleMark | null;
  // The TMDB collection a movie belongs to (a film and its sequels); missing on older cards.
  collection_id?: number | null;
  // Nido's AI age estimate, only when no country rated the title; age_baseline_min is its age.
  age_estimate?: AgeEstimate | null;
}

export interface AgeEstimate {
  age: number;
  // Content categories behind the age (keys of t.categories, or "other").
  categories: string[];
  model: string;
  estimated_at: string;
}

/** A title Nido gave an AI age estimate in the family's searches: a row of its list. */
export interface EstimatedTitle {
  title: { media_type: MediaType; tmdb_id: number };
  name: string;
  year: number | null;
  poster_url: string | null;
  age: number;
  categories: string[];
  estimated_at: string;
  noted_at: string;
}

export type RelatedKind = "collection" | "similar";

/** One poster of a card's Collection or Similar list. */
export interface RelatedItem {
  media_type: MediaType;
  tmdb_id: number;
  title: string;
  year: number | null;
  poster_url: string | null;
  // Whether it suits the family: rated above the youngest, hidden by the family, or with nowhere
  // to watch it in its regions. Similar titles are always "ok"; a collection shows every part.
  fit: "ok" | "age" | "hidden" | "unavailable";
  age: number | null;
  // The card's own title, in its place in the collection.
  current: boolean;
}

export interface RelatedList {
  kind: RelatedKind;
  // The collection's name in the page's language.
  name: string | null;
  items: RelatedItem[];
}

/** Requests a family made today, and its daily limit; null limit = no limit (owner families). */
export interface Quota {
  used: number;
  limit: number | null;
}

export interface SearchResult {
  regions: string[];
  results: TitleResult[];
  // The closest titles that break the profile, sent only when results is empty.
  near_misses?: TitleResult[];
  /** Matches for a title's name that do not fit the family or the page's filters, each with
   * its `misses`; shown folded above the cards. */
  name_misses?: TitleResult[];
  /** True when the cards are matches for a title's name, closest first: never re-sorted. */
  by_name?: boolean;
  /** Titles no country rated, held back until Nido estimates their age (api.estimateAges);
   * the ones that fit join the cards. */
  age_pending?: TitleResult[];
  attribution: string;
  // The family's searches today, on /api/search (today's picks are free and never carry it).
  quota?: Quota;
  // On /api/daily: the UTC day the picks are for.
  day?: string;
}

export interface ChatReply {
  session_id: string;
  // This answer's entry in the quality log, for 👍/👎.
  log_id: string;
  reply: string;
  results: SearchResult | null;
  // True when the question found nothing of its own and the cards are the page filters' picks.
  from_filters?: boolean;
  note: string | null;
  // The family's Ask Nido questions today.
  quota: Quota;
}

export interface WatchlistItem {
  title: { media_type: MediaType; tmdb_id: number };
  name: string;
  year: number | null;
  poster_url: string | null;
  added_at: string;
}

export interface Ban {
  // "age": hidden until the youngest child turns until_age; "always": for every age.
  scope: "age" | "always";
  until_age: number | null;
  at: string;
}

export interface TitleMark {
  key: string;
  title: { media_type: MediaType; tmdb_id: number };
  name: string;
  year: number | null;
  poster_url: string | null;
  seen: boolean;
  // When it was marked seen; missing on marks made before the server kept it.
  seen_at?: string | null;
  liked_adults: boolean;
  liked_child: boolean;
  // The opposite verdicts: per audience a title is liked, disliked or neither, never both.
  disliked_adults: boolean;
  disliked_child: boolean;
  // The kids love to watch it again and again.
  rewatch: boolean;
  // When it went on repeat; missing on marks made before the server kept it.
  rewatch_at?: string | null;
  ban: Ban | null;
  // False for a lifted age ban: kept so the family can still review it.
  ban_active: boolean;
  updated_at: string;
}

export interface BanRequest {
  scope: "age" | "always";
  until_age?: number;
  baseline_age?: number | null;
}

/** Only the fields sent change; `ban: null` lifts a ban. */
export interface MarkChange {
  seen?: boolean;
  liked_adults?: boolean;
  liked_child?: boolean;
  disliked_adults?: boolean;
  disliked_child?: boolean;
  rewatch?: boolean;
  ban?: BanRequest | null;
}

export interface AppConfig {
  services: { key: string; name: string }[];
  categories: string[];
  default_regions: string[];
  chat_enabled: boolean;
  // Whether card Details show audio and subtitles per service.
  languages_enabled?: boolean;
  auth: "firebase" | "none";
  attribution: string;
}

export interface FamilyMember {
  uid: string;
  email: string | null;
  role: "owner" | "member";
  joined_at: string;
  you: boolean;
}

export interface Family {
  role: "owner" | "member";
  members: FamilyMember[];
}

export interface AskEvent {
  kind: string;
  key?: string;
  at: string;
}

export interface AskTool {
  name: string;
  args: Record<string, unknown>;
  found?: {
    results: number;
    near_misses: number;
    titles?: { key: string; title: string | null; year: number | null; near_miss?: boolean }[];
    [extra: string]: unknown;
  };
}

/** One Ask Nido question as the Quality page shows it. */
export interface AskLog {
  id: string;
  family: string;
  yours: boolean;
  session: string;
  previous: string | null;
  at: string;
  locale: string;
  question: string;
  viewers: {
    ages?: number[];
    family_ages?: number[];
    avoid?: string[];
    services?: string[];
    regions?: string[];
    genres?: string[];
  };
  tools: AskTool[];
  reply: string;
  cards: { key: string; title: string | null; year: number | null; near_miss?: boolean }[];
  note: string | null;
  outcome: "ok" | "partial" | "budget" | "too_slow" | "busy" | "no_answer";
  error: string | null;
  latency_ms: number;
  model_calls: number;
  models: string[];
  tokens: { prompt: number; output: number };
  rating: "up" | "down" | null;
  comment: string | null;
  events: AskEvent[];
}

export interface QualityReport {
  days: number;
  summary: {
    questions: number;
    families: number;
    failed: number;
    partial: number;
    up: number;
    down: number;
    no_cards: number;
    acted: number;
    fallback: number;
    median_ms: number | null;
    slowest_ms: number | null;
  };
  items: AskLog[];
}
