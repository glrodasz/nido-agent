"""Function tools the agent calls. They return plain dicts (what ADK sends back to the model);
every value carries its source so the model can cite it and never has to invent one."""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from itertools import zip_longest
from typing import Any
from urllib.parse import quote_plus

from google.adk.tools import ToolContext

from nido.age_estimate import AgeEstimator, Spend
from nido.catalog import SERVICES_BY_KEY, SYSTEMS
from nido.config import Settings
from nido.models import (
    ADULT_AGE,
    FamilyProfile,
    GuidanceCategory,
    MediaType,
    Rating,
    Title,
    TitleRef,
)
from nido.ranking import (
    SHORTLIST_SIZE,
    AgeBaseline,
    Candidate,
    Ranked,
    age_baseline,
    assess,
    awaiting_age,
    evaluate,
    near_misses,
    shortlist,
)
from nido.sources import tmdb as tmdb_source
from nido.sources.omdb import OmdbClient, OmdbUnavailable
from nido.sources.tmdb import TmdbClient
from nido.store import Store

log = logging.getLogger(__name__)

# Session state key holding the family's banned title keys; the server sets it on every chat turn.
HIDDEN_STATE_KEY = "hidden_titles"
# Title keys the family marked as seen: tagged in tool output so the model favours new ones.
SEEN_STATE_KEY = "seen_titles"
# The page's language (en, es, pt): titles and synopses the tools return are in it.
LOCALE_STATE_KEY = "locale"
# Session state key holding the saved profile's limits ({"children_ages": [...], "avoid": [...],
# "services": [...]});
# the server sets it on every chat turn. The model writes the tool arguments and whatever the chat
# says can steer it ("my kid is 17 now", "violence is fine"), so the tools hold the saved profile
# as the floor: the model may narrow a search, never loosen it.
GUARD_STATE_KEY = "family_guard"

# The Find page's filters when the question was asked ({"media_type": "movie", "genres": [...],
# "exclude_genres": [...], ...}); the server sets it on every chat turn. The model was seen to
# drop them (a Christmas question lost the page's genres and its excluded ones), so find_titles
# fills in whatever the model leaves out instead of trusting it to copy them.
PAGE_FILTERS_STATE_KEY = "page_filters"

# released_since the model passes for "classics" or "any year": no release filter at all, where
# leaving the argument out means the page's choice.
ANY_YEAR = 1900

# Themes one search may ask for, and how long one may be: each is a TMDB keyword lookup.
MAX_THEMES = 3
MAX_THEME_CHARS = 40
# The model writes the themes and they go into a TMDB query and the quality log, so only words
# get through: no dots, slashes or symbols a link or an instruction would need.
THEME_NOISE = re.compile(r"[^\w' -]|_")

# Matches one name lookup reads details for, per media type (TMDB's first page of each), how
# many near misses it shows when nothing fits, and how long a name may be.
LOOKUP_POOL = 20
LOOKUP_MISSES = 5
# What a name match misses when it is the other kind than the page's filters ask for, and when
# no country has rated it; nido.i18n translates both.
OTHER_KIND = {
    MediaType.MOVIE: "It is a movie, and your filters are set to series.",
    MediaType.TV: "It is a series, and your filters are set to movies.",
}
UNRATED = "No official age rating found in any reference country."
# Unrated titles a search hands back for the page to estimate ("age_pending"), best first, and
# how many estimates one request may start at once. A name look-up estimates its own matches.
MAX_PENDING = 8
ESTIMATES_AT_ONCE = 4
MAX_NAME_CHARS = 80

# Genres Nido never suggests to a family with a child under 18 (AGENTS.md keeps them off the page
# too). The page not offering them is not enough: the model writes the genres of a search, a theme
# such as "serial killer" leads straight to them, and a hand-written request can name them. Most
# of what they hold for a young child are titles no country has rated, which the age rule lets
# through with a caution. "War" also matches the series genre "War & Politics".
NEVER_SUGGESTED = ("Horror", "Thriller", "Crime", "War")

# Regions one search may cover: each one multiplies the TMDB calls a search makes.
MAX_REGIONS = 5
# Posters one Similar list shows, and how many of TMDB's suggestions are checked to find them.
SIMILAR_SIZE = 12
SIMILAR_POOL = 20
RELATED_KINDS = ("collection", "similar")
IMDB_ID = re.compile(r"tt\d{5,10}")


def never_suggested(genres: list[str]) -> bool:
    """Whether a title's genres hold one Nido never suggests to a family with children."""
    barred = {g.lower() for g in NEVER_SUGGESTED}
    return any(part.strip().lower() in barred for g in genres for part in g.split("&"))


def guarded_ages(requested: list[int], guard: dict[str, Any] | None) -> list[int]:
    """The children who watch this time: only children in the saved profile ("only the 9-year-old
    tonight" keeps [9]); an age the profile does not have falls back to the whole family."""
    saved = [int(a) for a in (guard or {}).get("children_ages") or []]
    if not saved:
        return requested
    kept = [a for a in requested if a in saved]
    return kept or saved


def guarded_avoid(requested: list[str] | None, guard: dict[str, Any] | None) -> list[str]:
    """Categories to avoid: the saved ones always, plus any the parent adds in the chat."""
    saved = list((guard or {}).get("avoid") or [])
    return list(dict.fromkeys([*saved, *(requested or [])]))


def guarded_services(requested: list[str], guard: dict[str, Any] | None) -> list[str]:
    """The services the family really has: the saved ones when the profile is known, so a chat
    cannot make a card say "included" for a service the family does not pay for."""
    saved = (guard or {}).get("services")
    return list(saved) if saved is not None else requested


def clean_themes(themes: list[str] | None) -> list[str]:
    """Lowercase words or short phrases, at most MAX_THEMES of them."""
    out = [
        " ".join(THEME_NOISE.sub(" ", t.lower()).split())[:MAX_THEME_CHARS].strip()
        for t in themes or []
        if isinstance(t, str)
    ]
    return list(dict.fromkeys(t for t in out if t))[:MAX_THEMES]


def with_page_filters(args: dict[str, Any], page: dict[str, Any] | None) -> dict[str, Any]:
    """The model's find_titles arguments on top of the Find page's filters: an argument the
    model leaves out takes the page's value, and the page's excluded genres always apply, except
    one this request asks for by name. A question about the other media type (series while the
    page is on movies) keeps only the excluded genres: lengths and genre lists differ by type."""
    if not page:
        return args
    out = dict(args)
    asked = {g.strip().lower() for g in args.get("genres") or []}
    out["exclude_genres"] = list(
        dict.fromkeys(
            [
                *(args.get("exclude_genres") or []),
                *(g for g in page.get("exclude_genres") or [] if g.strip().lower() not in asked),
            ]
        )
    )
    # No year from the model means the page's choice; ANY_YEAR ("classics", "any year") lifts it.
    since = args.get("released_since") or page.get("released_since")
    out["released_since"] = since if since and since > ANY_YEAR else None
    if page.get("media_type") != args.get("media_type"):
        return out
    if not args.get("genres") and page.get("genres"):
        excluded = {g.strip().lower() for g in args.get("exclude_genres") or []}
        out["genres"] = [g for g in page["genres"] if g.strip().lower() not in excluded]
        out["match_all_genres"] = bool(page.get("match_all_genres"))
    # A length the request names replaces the page's whole range: "something short" on a page
    # set to 40 minutes or more must not end up between 40 and 40.
    asked_length = any(args.get(n) is not None for n in ("min_runtime_min", "max_runtime_min"))
    for name in ("min_runtime_min", "max_runtime_min", "min_imdb_rating"):
        if name != "min_imdb_rating" and asked_length:
            continue
        if out.get(name) is None and page.get(name) is not None:
            out[name] = page[name]
    return out


def _words(text: str) -> list[str]:
    """Lowercase words without accents: "Eva y Beba" and "EVA Y BEBÁ" give the same list."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.findall(r"[^\W_]+", text.lower())


UNRELATED = 3


def name_closeness(query: str, title: Title) -> int:
    """How close a title's name is to what was asked, in any of its languages; lower is closer.
    0 the very name, 1 a name that starts with it, 2 a name with all its words, 3 the rest
    (TMDB also matches alternative titles the details do not carry)."""
    asked = _words(query)
    names = [title.name, title.original_name or "", *(t.name for t in title.translations.values())]
    best = UNRELATED
    for name in names:
        words = _words(name)
        if not asked or not words:
            continue
        if words == asked:
            return 0
        if words[: len(asked)] == asked:
            best = min(best, 1)
        elif set(asked) <= set(words):
            best = min(best, 2)
    return best


def clean_regions(regions: list[str] | None) -> list[str]:
    """Two-letter codes only, at most MAX_REGIONS of them."""
    out = [r.strip().upper() for r in regions or [] if isinstance(r, str)]
    return list(dict.fromkeys(r for r in out if len(r) == 2 and r.isalpha()))[:MAX_REGIONS]


# Discover sorts by worldwide popularity, so for young children its first page is mostly titles
# rated older (a 4-year-old's series pool opens with Raw, Friends and Seinfeld). Details are read
# page by page until ENOUGH_ELIGIBLE titles pass the age and availability rules, so the shortlist
# ranks among titles the family can actually watch, not among whatever happens to be popular.
DISCOVER_PAGE_SIZE = 20
MAX_DISCOVER_PAGES = 8
ENOUGH_ELIGIBLE = 30


# Cache lifetimes. Offers change monthly, so details (which carry them) are re-fetched daily; the
# OMDb free key allows about 1,000 calls a day, so IMDb scores are kept for a week.
DETAILS_TTL = timedelta(days=1)
PROVIDERS_TTL = timedelta(days=7)
RATING_TTL = timedelta(days=7)
# How long OMDb is left alone after it fails (its free key has a daily limit).
OMDB_PAUSE = timedelta(minutes=10)


# Discover filters by one country's certification. US ratings are the most complete on TMDB, so
# they pre-filter the pool one step looser than the child's age (a title that is US PG-13 can
# still have a median of 11); the homologated baseline decides afterwards. Orders follow TMDB's
# /certification/{movie,tv}/list, which `certification.lte` compares by.
US_ORDER = {
    MediaType.MOVIE: ("G", "PG", "PG-13", "R", "NC-17"),
    MediaType.TV: ("TV-Y", "TV-Y7", "TV-G", "TV-PG", "TV-14", "TV-MA"),
}


def prefilter_certification(youngest: int, kind: MediaType = MediaType.MOVIE) -> str:
    """Loosest US rating worth fetching details for, given the youngest child's age."""
    us = SYSTEMS["US"]
    order = US_ORDER[kind]
    allowed = [i for i, v in enumerate(order) if (us.age_for(v) or 0) <= youngest]
    return order[min(max(allowed, default=-1) + 1, len(order) - 1)]


class Toolbox:
    def __init__(
        self, settings: Settings, cache: Store | None = None, ages: AgeEstimator | None = None
    ) -> None:
        self._settings = settings
        self._cache = cache
        # AI age estimates for titles no country rated; none without a cache to keep them in.
        self.ages = ages or (AgeEstimator(settings, cache) if cache is not None else None)
        self._tmdb: TmdbClient | None = None
        self._omdb: OmdbClient | None = None
        self._omdb_resumes = datetime.min.replace(tzinfo=UTC)

    def _clients(self) -> tuple[TmdbClient, OmdbClient | None]:
        if not self._settings.tmdb_token:
            raise RuntimeError("TMDB_API_TOKEN is not set")
        if self._tmdb is None:
            self._tmdb = TmdbClient(
                self._settings.tmdb_token,
                language=self._settings.language,
                timeout_s=self._settings.http_timeout_s,
            )
        if self._omdb is None and self._settings.omdb_key:
            self._omdb = OmdbClient(
                self._settings.omdb_key, timeout_s=self._settings.http_timeout_s
            )
        return self._tmdb, self._omdb

    async def _cached(
        self, key: str, ttl: timedelta, fetch: Any
    ) -> tuple[dict[str, Any], datetime]:
        """`fetch()` through the cache; returns the payload and when it was really retrieved."""
        if self._cache is not None:
            hit = await self._cache.cache_get(key, ttl)
            if hit is not None:
                return hit.data, hit.retrieved_at
        data = await fetch()
        if self._cache is not None:
            return data, await self._cache.cache_put(key, data, ttl)
        return data, datetime.now(UTC)

    async def _details(
        self, media_type: MediaType, tmdb_id: int
    ) -> tuple[dict[str, Any], datetime]:
        tmdb, _ = self._clients()
        # v3: payloads carry videos (trailers) and es/pt translations; older cached ones do not.
        key = f"tmdb:details:v3:{media_type}:{tmdb_id}:{self._settings.language}"
        return await self._cached(key, DETAILS_TTL, lambda: tmdb.details(media_type, tmdb_id))

    async def _provider_ids(self, kind: MediaType, region: str) -> dict[str, list[int]]:
        tmdb, _ = self._clients()
        data, _ = await self._cached(
            f"tmdb:providers:{kind}:{region}",
            PROVIDERS_TTL,
            lambda: tmdb.provider_ids(kind, region),
        )
        return data

    async def _genres(self, kind: MediaType) -> dict[str, int]:
        tmdb, _ = self._clients()
        data, _ = await self._cached(
            f"tmdb:genres:{kind}:{self._settings.language}",
            PROVIDERS_TTL,
            lambda: tmdb.genres(kind),
        )
        return data

    async def _keywords(self, themes: list[str]) -> dict[str, int]:
        """Themes -> TMDB keywords (name -> id): the keyword named exactly like the theme, or
        TMDB's best match when there is none. A theme TMDB does not know is dropped."""
        if not themes:
            return {}
        tmdb, _ = self._clients()
        out: dict[str, int] = {}
        for theme in themes:
            found, _ = await self._cached(
                f"tmdb:keywords:{theme}", PROVIDERS_TTL, lambda theme=theme: tmdb.keywords(theme)
            )
            exact = {n: i for n, i in found.items() if n.lower() == theme}
            out.update(exact or dict(list(found.items())[:1]))
        return out

    async def _imdb_rating(self, ref: TitleRef, imdb_id: str) -> Rating | None:
        _, omdb = self._clients()
        if omdb is None or datetime.now(UTC) < self._omdb_resumes:
            return None

        async def fetch() -> dict[str, Any]:
            rating = await omdb.imdb_rating(ref, imdb_id)
            # A miss is cached too, so a title OMDb lacks does not spend a call on every search.
            return {"rating": rating.model_dump(mode="json") if rating else None}

        try:
            data, _ = await self._cached(f"omdb:{imdb_id}", RATING_TTL, fetch)
        except OmdbUnavailable as exc:
            # The IMDb score is an extra: without it the search still answers, and OMDb is left
            # alone for a while instead of being asked again for every title.
            self._omdb_resumes = datetime.now(UTC) + OMDB_PAUSE
            log.warning("IMDb scores paused for %s: OMDb %s", OMDB_PAUSE, exc)
            return None
        return Rating.model_validate(data["rating"]) if data.get("rating") else None

    async def _candidate(
        self, media_type: MediaType, tmdb_id: int, regions: list[str]
    ) -> Candidate:
        """Title, ratings and offers from TMDB; the IMDb score is added later (see _rate)."""
        data, retrieved_at = await self._details(media_type, tmdb_id)
        candidate = Candidate(
            title=tmdb_source.parse_title(media_type, data),
            classifications=tmdb_source.parse_classifications(media_type, data, now=retrieved_at),
            availability=[
                offer
                for region in regions
                for offer in tmdb_source.parse_availability(
                    media_type, data, region, now=retrieved_at
                )
            ],
        )
        if self.ages is not None and age_baseline(candidate.classifications) is None:
            # Only an estimate already made: reading one is a cache read, making one a model call.
            candidate.estimate = await self.ages.cached(
                TitleRef(media_type=media_type, tmdb_id=tmdb_id)
            )
        return candidate

    async def _rate(self, candidate: Candidate) -> None:
        title = candidate.title
        if title.imdb_id:
            candidate.rating = await self._imdb_rating(
                TitleRef(media_type=title.media_type, tmdb_id=title.tmdb_id), title.imdb_id
            )

    async def find_titles(
        self,
        media_type: str,
        children_ages: list[int],
        services: list[str],
        genres: list[str] | None = None,
        max_runtime_min: int | None = None,
        min_imdb_rating: float | None = None,
        avoid: list[str] | None = None,
        regions: list[str] | None = None,
        min_runtime_min: int | None = None,
        prefer_genres: list[str] | None = None,
        released_since: int | None = None,
        exclude_genres: list[str] | None = None,
        match_all_genres: bool = False,
        themes: list[str] | None = None,
        tool_context: ToolContext | None = None,
    ) -> dict[str, Any]:
        """Find a short, ranked list of movies or series for the family.

        Args:
            media_type: "movie" or "tv".
            children_ages: ages of the children who will watch, e.g. [6, 9].
            services: subscribed services, any of: netflix, disney_plus, hbo_max, prime_video,
                apple_tv_plus.
            genres: only titles with at least one of these genres, e.g. ["Adventure", "Comedy"].
                Pass it only when this request names a genre; left out, the genres chosen on
                the page apply.
            max_runtime_min: longest acceptable runtime in minutes (episode length for series).
                For short films ("shorts", "something quick for the little one") use 40.
            min_imdb_rating: lowest acceptable IMDb score, 0-10.
            min_runtime_min: shortest acceptable runtime in minutes, e.g. 60 for "a proper
                movie, not a short". Omit unless the parent asks for something longer.
            avoid: content categories to avoid, any of: violence, frightening, language,
                sex_nudity, romance, substances, bullying_discrimination, death_grief,
                imitable_behavior.
            regions: catalog regions to search, ISO codes like ["SE"]; omit for the family's
                default. Only affects where titles can be watched, not age ratings.
            prefer_genres: genres to rank higher without excluding others, e.g. the family's
                favourites.
            released_since: only titles released in this year or later (series: that aired an
                episode since then, so a series still running counts as recent). Left out, the
                page's choice applies; pass 1900 for classics, older titles or any year.
            exclude_genres: leave out every title with any of these genres, e.g. ["Comedy"] for
                "animation but no comedy".
            match_all_genres: true when a title needs every genre in `genres`, e.g. a romantic
                comedy is genres ["Comedy", "Romance"] with match_all_genres true.
            themes: what the titles must be about, when the request names a theme, an occasion
                or a subject instead of a genre: one to three TMDB keywords, in English and
                lowercase whatever language the parent writes in, e.g. ["christmas"] for
                "Navidad en familia", ["dinosaur"], ["halloween"], ["road trip"]. A title with
                any of them matches.
        """
        # Banned titles and the profile's limits come from session state the server writes each
        # turn, never from the model.
        hidden = tool_context.state.get(HIDDEN_STATE_KEY, []) if tool_context else []
        guard = tool_context.state.get(GUARD_STATE_KEY) if tool_context else None
        page = tool_context.state.get(PAGE_FILTERS_STATE_KEY) if tool_context else None
        chosen = with_page_filters(
            {
                "media_type": media_type,
                "genres": genres,
                "exclude_genres": exclude_genres,
                "match_all_genres": match_all_genres,
                "max_runtime_min": max_runtime_min,
                "min_runtime_min": min_runtime_min,
                "min_imdb_rating": min_imdb_rating,
                "released_since": released_since,
            },
            page,
        )
        output = await self.search(
            **chosen,
            children_ages=guarded_ages(children_ages, guard),
            services=guarded_services(services, guard),
            avoid=guarded_avoid(avoid, guard),
            regions=regions,
            prefer_genres=prefer_genres,
            themes=themes,
            hidden=hidden,
            locale=tool_context.state.get(LOCALE_STATE_KEY, "en") if tool_context else "en",
        )
        if page:
            # What the search really ran with, for the quality log: the model's arguments alone
            # no longer tell.
            output = {**output, "searched_with": {k: v for k, v in chosen.items() if v}}
        return tag_seen(output, tool_context.state.get(SEEN_STATE_KEY, []) if tool_context else [])

    async def search(
        self,
        media_type: str,
        children_ages: list[int],
        services: list[str],
        genres: list[str] | None = None,
        max_runtime_min: int | None = None,
        min_imdb_rating: float | None = None,
        avoid: list[str] | None = None,
        regions: list[str] | None = None,
        min_runtime_min: int | None = None,
        prefer_genres: list[str] | None = None,
        released_since: int | None = None,
        exclude_genres: list[str] | None = None,
        match_all_genres: bool = False,
        themes: list[str] | None = None,
        hidden: list[str] | None = None,
        locale: str = "en",
    ) -> dict[str, Any]:
        """find_titles without the model: `hidden` lists title keys ("movie:123") the family
        banned, which never reach details, ranking or near misses. Titles and synopses come in
        `locale` (en, es, pt), English where TMDB has no translation. `themes` (TMDB keywords
        like "christmas") keep only titles about one of them; when no title about them fits the
        family, the search runs again without them and says so in "themes_without_matches"."""
        kind = MediaType(media_type)
        regions = clean_regions(regions) or clean_regions(list(self._settings.regions))
        barred = NEVER_SUGGESTED if any(a < ADULT_AGE for a in children_ages) else ()
        wanted = genres or prefer_genres or exclude_genres or barred
        available = await self._genres(kind) if wanted else {}
        excluded = tmdb_source.resolve_genres([*(exclude_genres or []), *barred], available)
        # A genre both asked for and excluded is excluded: leaving it out is what was said last.
        required = {
            n: i
            for n, i in tmdb_source.resolve_genres(genres or [], available).items()
            if n not in excluded
        }
        preferred = tmdb_source.resolve_genres(prefer_genres or [], available)
        profile = FamilyProfile(
            children_ages=children_ages,
            regions=regions,
            services=[s for s in services if s in SERVICES_BY_KEY],
            preferred_genres=sorted({*required, *preferred} - set(excluded)),
            avoid_categories=[GuidanceCategory(a) for a in avoid or [] if a in GuidanceCategory],
            max_runtime_min=max_runtime_min,
            min_runtime_min=min_runtime_min,
            min_imdb_rating=min_imdb_rating,
        )
        themes = clean_themes(themes)
        keywords = await self._keywords(themes)

        async def run(
            keyword_ids: list[int],
        ) -> tuple[list[Ranked], list[Candidate], list[Ranked]]:
            candidates = await self._pool(
                kind,
                regions,
                profile,
                required,
                set(hidden or []),
                released_since,
                excluded,
                match_all_genres,
                keyword_ids,
            )
            # OMDb's free key allows about 1,000 calls a day: only titles that pass the age and
            # availability rules are worth an IMDb lookup.
            unrated = profile.model_copy(update={"min_imdb_rating": None})
            # A title no country rated waits for its AI estimate: the page asks for it after the
            # cards show (age_pending), and it joins them only if it fits.
            waiting = [c for c in candidates if awaiting_age(c, profile)]
            ready = [c for c in candidates if not awaiting_age(c, profile)]
            eligible = [c for c in ready if evaluate(c, unrated)]
            first_waiting = [c for c in waiting if evaluate(c, unrated)][: MAX_PENDING * 2]
            await asyncio.gather(*(self._rate(c) for c in [*eligible, *first_waiting]))
            pending = shortlist(first_waiting, profile, MAX_PENDING) if self.estimating else []
            return shortlist(ready, profile), ready, pending

        ranked, candidates, pending = await run(list(keywords.values()))
        # A theme nothing fits (or TMDB has no keyword for) must not leave the family with an
        # empty page: the same search without it, flagged so the model can say so.
        unmatched = bool(themes) and not (keywords and ranked)
        if unmatched and keywords:
            ranked, candidates, pending = await run([])
        # Nothing to suggest is a dead end: show the closest titles, labelled with what they miss.
        missed = [] if ranked else near_misses(candidates, profile)
        never = set(tmdb_source.resolve_genres(barred, available))
        # A genre TMDB does not have, or one Nido never suggests: the search ran without it.
        ignored = [
            g for g in genres or [] if not set(tmdb_source.resolve_genres([g], available)) - never
        ]
        return {
            "regions": regions,
            **({"ignored_genres": ignored} if ignored else {}),
            **({"themes": sorted(keywords)} if keywords and not unmatched else {}),
            **({"themes_without_matches": themes} if unmatched else {}),
            "results": [_present(r, regions, locale) for r in ranked],
            "near_misses": [_present(r, regions, locale) for r in missed],
            **({"age_pending": [_present(r, regions, locale) for r in pending]} if pending else {}),
            "attribution": "Metadata: TMDB. Streaming availability: JustWatch via TMDB.",
        }

    @property
    def estimating(self) -> bool:
        return self.ages is not None and self.ages.enabled

    async def estimate_ages(
        self,
        refs: list[TitleRef],
        profile: FamilyProfile,
        spend: Spend,
        hidden: list[str] | None = None,
        locale: str = "en",
    ) -> tuple[dict[str, Any], list[Candidate]]:
        """The cards of a search's "age_pending" titles that fit the family once Nido estimated
        their age, and every candidate that has an estimate now (for the family's list).

        The search already checked these titles against its filters, so only the rules that
        keep a title away from a child count here: the age, the genres Nido never suggests, the
        family's bans, and somewhere to watch it."""
        regions = clean_regions(profile.regions) or clean_regions(list(self._settings.regions))
        profile = profile.model_copy(
            update={
                "regions": regions,
                "max_runtime_min": None,
                "min_runtime_min": None,
                "min_imdb_rating": None,
            }
        )
        banned = set(hidden or [])
        refs = list({r.key: r for r in refs if r.key not in banned}.values())[:MAX_PENDING]
        at_once = asyncio.Semaphore(ESTIMATES_AT_ONCE)

        async def one(ref: TitleRef) -> Candidate:
            candidate = await self._candidate(ref.media_type, ref.tmdb_id, regions)
            if self.ages is not None and awaiting_age(candidate, profile):
                async with at_once:
                    candidate.estimate = await self.ages.estimate(candidate.title, spend)
            return candidate

        found = await asyncio.gather(*(one(r) for r in refs), return_exceptions=True)
        candidates = [c for c in found if isinstance(c, Candidate)]
        barred = profile.youngest < ADULT_AGE
        fits = [
            c
            for c in candidates
            if not awaiting_age(c, profile)
            and evaluate(c, profile)
            and not (barred and never_suggested(c.title.genres))
        ]
        await asyncio.gather(*(self._rate(c) for c in fits))
        ranked = [r for c in fits if (r := evaluate(c, profile)) is not None]
        output = {
            "regions": regions,
            "results": [_present(r, regions, locale) for r in ranked],
        }
        return output, [c for c in candidates if c.estimate is not None]

    async def _pool(
        self,
        kind: MediaType,
        regions: list[str],
        profile: FamilyProfile,
        genres: dict[str, int],
        hidden: set[str],
        released_since: int | None = None,
        excluded: dict[str, int] | None = None,
        all_genres: bool = False,
        keyword_ids: list[int] | None = None,
    ) -> list[Candidate]:
        """Candidates read one discover page at a time (every region's page interleaved), until
        ENOUGH_ELIGIBLE pass the age and availability rules or discover runs out. Banned titles
        are skipped before their details are read; titles with an excluded genre never count."""
        excluded = excluded or {}
        tmdb, _ = self._clients()
        unrated = profile.model_copy(update={"min_imdb_rating": None})
        seen: set[int] = set()
        candidates: list[Candidate] = []
        for page in range(1, MAX_DISCOVER_PAGES + 1):
            pages = await asyncio.gather(
                *(
                    self._discover(
                        tmdb,
                        kind,
                        region,
                        profile,
                        list(genres.values()),
                        page,
                        released_since,
                        list(excluded.values()),
                        all_genres,
                        *([keyword_ids] if keyword_ids else []),
                    )
                    for region in regions
                )
            )
            ids = [
                tmdb_id
                for tmdb_id in _interleave(pages)
                if tmdb_id not in seen
                and TitleRef(media_type=kind, tmdb_id=tmdb_id).key not in hidden
            ]
            seen.update(ids)
            fetched = await asyncio.gather(
                *(self._candidate(kind, tmdb_id, regions) for tmdb_id in ids)
            )
            # Discover already leaves them out; the details are checked too, so an excluded
            # genre can never slip in, not even as a near miss.
            candidates += [
                c
                for c in fetched
                if not set(c.title.genres) & set(excluded)
                and (not all_genres or set(genres) <= set(c.title.genres))
            ]
            eligible = sum(
                1 for c in candidates if evaluate(c, unrated) and not awaiting_age(c, profile)
            )
            if eligible >= ENOUGH_ELIGIBLE or all(len(p) < DISCOVER_PAGE_SIZE for p in pages):
                break
        return candidates

    async def _discover(
        self,
        tmdb: TmdbClient,
        kind: MediaType,
        region: str,
        profile: FamilyProfile,
        genre_ids: list[int],
        page: int,
        released_since: int | None = None,
        without_genre_ids: list[int] | None = None,
        all_genres: bool = False,
        keyword_ids: list[int] | None = None,
    ) -> list[int]:
        providers = await self._provider_ids(kind, region)
        provider_ids = [pid for key in profile.services for pid in providers.get(key, [])]
        found = await tmdb.discover(
            kind,
            region=region,
            provider_ids=provider_ids,
            genre_ids=genre_ids,
            without_genre_ids=without_genre_ids or [],
            all_genres=all_genres,
            keyword_ids=keyword_ids or [],
            max_certification=prefilter_certification(profile.youngest, kind),
            certification_country="US",
            max_runtime_min=profile.max_runtime_min if kind is MediaType.MOVIE else None,
            min_runtime_min=profile.min_runtime_min if kind is MediaType.MOVIE else None,
            min_year=released_since,
            page=page,
        )
        return [t.tmdb_id for t in found]

    async def look_up_title(
        self,
        name: str,
        children_ages: list[int],
        services: list[str],
        max_runtime_min: int | None = None,
        min_imdb_rating: float | None = None,
        avoid: list[str] | None = None,
        regions: list[str] | None = None,
        tool_context: ToolContext | None = None,
    ) -> dict[str, Any]:
        """Find titles by name, movies and series at once. Use it instead of find_titles
        whenever the request is, or may be, the name of a movie or series: "is Bluey OK for
        us?", "eva y beba", "the paddington movies", a single word like "totoro". The name can be
        in any language (the original or a translated one) and can be only part of the title.

        Args:
            name: the name as the parent wrote it, e.g. "Gabby's Dollhouse" or "eva y beba".
                Never translate it and never add words to it.
            children_ages: ages of the children who will watch, e.g. [6, 9].
            services: subscribed services, any of: netflix, disney_plus, hbo_max, prime_video,
                apple_tv_plus.
            max_runtime_min: longest acceptable runtime in minutes, only when this request
                names one.
            min_imdb_rating: lowest acceptable IMDb score, 0-10, only when this request names
                one.
            avoid: content categories to avoid (same values as find_titles).
            regions: catalog regions, ISO codes like ["SE"]; omit for the family's default.
        """
        hidden = tool_context.state.get(HIDDEN_STATE_KEY, []) if tool_context else []
        guard = tool_context.state.get(GUARD_STATE_KEY) if tool_context else None
        page = tool_context.state.get(PAGE_FILTERS_STATE_KEY) if tool_context else None
        output = await self.look_up(
            name,
            guarded_ages(children_ages, guard),
            guarded_services(services, guard),
            max_runtime_min=max_runtime_min,
            min_imdb_rating=min_imdb_rating,
            avoid=guarded_avoid(avoid, guard),
            regions=regions,
            hidden=hidden,
            locale=tool_context.state.get(LOCALE_STATE_KEY, "en") if tool_context else "en",
            page_media_type=(page or {}).get("media_type"),
        )
        return tag_seen(output, tool_context.state.get(SEEN_STATE_KEY, []) if tool_context else [])

    async def look_up(
        self,
        name: str,
        children_ages: list[int],
        services: list[str],
        max_runtime_min: int | None = None,
        min_imdb_rating: float | None = None,
        avoid: list[str] | None = None,
        regions: list[str] | None = None,
        hidden: list[str] | None = None,
        locale: str = "en",
        named_only: bool = False,
        page_media_type: str | None = None,
        spend: Spend | None = None,
    ) -> dict[str, Any]:
        """look_up_title without the model: the movies and series TMDB finds for `name`, which
        it matches against original and translated titles and against parts of them. The ones
        that fit the family land in "results", the closest names first. Matches by name that do
        not fit land in "name_misses", each with what it misses: rated above the youngest
        child, rated by no country, over a limit asked for, or the other kind than
        `page_media_type` (the page's Movies or Series filter); the page folds them away.
        Titles the family hid and titles not streaming in its regions never show, only their
        names ("hidden", "not_available"). `named_only` keeps only titles whose name, in one
        of its languages, has every word asked for: what the server uses to try a whole
        question as a name. With `spend`, matches no country rated get Nido's AI age estimate
        first (at most LOOKUP_MISSES of them), so they land where the estimate puts them; the
        estimate counts against what `spend` allows."""
        regions = clean_regions(regions) or clean_regions(list(self._settings.regions))
        profile = FamilyProfile(
            children_ages=children_ages,
            regions=regions,
            services=[s for s in services if s in SERVICES_BY_KEY],
            avoid_categories=[GuidanceCategory(a) for a in avoid or [] if a in GuidanceCategory],
            max_runtime_min=max_runtime_min,
            min_imdb_rating=min_imdb_rating,
        )
        out: dict[str, Any] = {
            "regions": regions,
            "results": [],
            "near_misses": [],
            # The cards are matches for a name, closest first: the page keeps this order.
            "by_name": True,
            "attribution": "Metadata: TMDB. Streaming availability: JustWatch via TMDB.",
        }
        name = " ".join(name.split())[:MAX_NAME_CHARS]
        tmdb, _ = self._clients()
        # The parent rarely says, and often does not know, whether a title is a movie or a
        # series: a guess searched the wrong one and found nothing ("Ivy + Bean" as a series).
        kinds = (MediaType.MOVIE, MediaType.TV)
        pages = (
            await asyncio.gather(*(tmdb.search(kind, name, locale) for kind in kinds))
            if name
            else []
        )
        # Movies and series take turns, so the best match of each comes first.
        found = [
            (kind, page[i])
            for i in range(LOOKUP_POOL)
            for kind, page in zip(kinds, pages, strict=False)
            if i < len(page)
        ]
        if not found:
            return {**out, "not_found": name}
        banned = set(hidden or [])
        hidden_names = [
            t.name
            for kind, t in found
            if TitleRef(media_type=kind, tmdb_id=t.tmdb_id).key in banned
        ]
        candidates = await asyncio.gather(
            *(
                self._candidate(kind, t.tmdb_id, regions)
                for kind, t in found
                if TitleRef(media_type=kind, tmdb_id=t.tmdb_id).key not in banned
            )
        )
        # Like the search: an IMDb lookup only for titles the family can watch.
        unrated = profile.model_copy(update={"min_imdb_rating": None})
        await asyncio.gather(*(self._rate(c) for c in candidates if evaluate(c, unrated)))
        # TMDB's order is kept inside each closeness tier (the sort is stable).
        candidates = sorted(candidates, key=lambda c: name_closeness(name, c.title))
        if named_only:
            candidates = [c for c in candidates if name_closeness(name, c.title) < UNRELATED]
        if spend is not None and self.ages is not None:
            unrated = [
                c
                for c in candidates
                if awaiting_age(c, profile)
                and name_closeness(name, c.title) < UNRELATED
                and assess(c, profile) is not None
            ][:LOOKUP_MISSES]
            at_once = asyncio.Semaphore(ESTIMATES_AT_ONCE)
            ages = self.ages

            async def guess(c: Candidate) -> None:
                async with at_once:
                    c.estimate = await ages.estimate(c.title, spend)

            await asyncio.gather(*(guess(c) for c in unrated))
        other = MediaType(page_media_type) if page_media_type in set(MediaType) else None
        fits: list[dict[str, Any]] = []
        missing: list[dict[str, Any]] = []
        unavailable: list[str] = []
        for c in candidates:
            ranked = assess(c, profile)
            if ranked is None:
                unavailable.append(c.title.name)
                continue
            card = _present(ranked, regions, locale)
            misses = [
                *(
                    [OTHER_KIND[c.title.media_type]]
                    if other not in (None, c.title.media_type)
                    else []
                ),
                *([] if ranked.baseline else [UNRATED]),
                *ranked.misses,
            ]
            if not misses:
                fits.append(card)
            # A name that only shares a word is no match worth folding away.
            elif name_closeness(name, c.title) < UNRELATED:
                cautions = [x for x in card["cautions"] if x != UNRATED]
                missing.append({**card, "misses": misses, "cautions": cautions})
        out["results"] = fits[:SHORTLIST_SIZE]
        # A title that only is the other kind suits the family: it goes before the ones rated
        # older or not rated, so the few that show are the ones worth opening.
        kinds_only = set(OTHER_KIND.values())
        missing.sort(key=lambda card: not set(card["misses"]) <= kinds_only)
        out["name_misses"] = missing[:LOOKUP_MISSES]
        if hidden_names:
            out["hidden"] = hidden_names[0]
            out["note"] = "The family marked this title Don't suggest: say so, never recommend it."
        if unavailable and not fits and not missing:
            out["not_available"] = unavailable[0]
        return out

    async def details(
        self, media_type: str, tmdb_id: int, profile: FamilyProfile, locale: str = "en"
    ) -> dict[str, Any]:
        """One title the family already knows (from the watchlist or its marks), as a result card
        judged against its profile. Unlike look_up it never drops the title: one that is not
        streaming in the family's regions still opens, with a caution saying so."""
        kind = MediaType(media_type)
        regions = clean_regions(profile.regions) or clean_regions(list(self._settings.regions))
        profile = profile.model_copy(update={"regions": regions})
        candidate = await self._candidate(kind, tmdb_id, regions)
        await self._rate(candidate)
        ranked = assess(candidate, profile)
        if ranked is None:
            baseline = age_baseline(candidate.classifications)
            misses = (
                [f"Rated {baseline.age}+, and your youngest is {profile.youngest}."]
                if baseline and baseline.age > profile.youngest
                else []
            )
            if baseline is None and candidate.estimate is not None:
                baseline = AgeBaseline(age=candidate.estimate.age, by_country={}, estimated=True)
                if baseline.age > profile.youngest:
                    misses = [
                        f"Nido's AI estimates it at {baseline.age}+, and your youngest is "
                        f"{profile.youngest}."
                    ]
            ranked = Ranked(
                candidate=candidate,
                score=0.0,
                included=False,
                baseline=baseline,
                reasons=[],
                cautions=["Not streaming in your regions right now."],
                misses=misses,
            )
        return _present(ranked, regions, locale)

    async def _related_ids(
        self, kind: str, media_type: MediaType, tmdb_id: int
    ) -> tuple[list[int], dict[str, Any]]:
        """The TMDB ids behind a card's Collection or Similar list, in TMDB's order, and the
        collection's names. Cached like every TMDB answer."""
        tmdb, _ = self._clients()
        if kind == "similar":
            data, _ = await self._cached(
                f"tmdb:related:v1:{media_type}:{tmdb_id}",
                DETAILS_TTL,
                lambda: tmdb.related_ids(media_type, tmdb_id),
            )
            return [i for i in data["ids"] if i != tmdb_id][:SIMILAR_POOL], {}
        details, _ = await self._details(media_type, tmdb_id)
        collection_id = (details.get("belongs_to_collection") or {}).get("id")
        if media_type is not MediaType.MOVIE or not collection_id:
            return [], {}
        data, _ = await self._cached(
            f"tmdb:collection:v1:{collection_id}:{self._settings.language}",
            DETAILS_TTL,
            lambda: tmdb.collection(int(collection_id)),
        )
        return list(data["ids"]), data

    async def related(
        self,
        kind: str,
        media_type: str,
        tmdb_id: int,
        profile: FamilyProfile,
        hidden: list[str] | None = None,
        locale: str = "en",
    ) -> dict[str, Any]:
        """The posters under a card's Collection or Similar button, judged against the family.

        Similar titles are suggestions, so they follow the search's rules and more: only titles
        with an official rating at or under the youngest child's age, that can be watched in the
        family's regions and that the family did not hide. A collection is a fact about the
        title, so every part shows, in release order, and each one says whether it fits ("ok"),
        is rated above the youngest ("age"), was hidden by the family ("hidden") or cannot be
        watched in its regions ("unavailable").
        """
        if kind not in RELATED_KINDS:
            raise ValueError(f"unknown related kind: {kind}")
        media = MediaType(media_type)
        regions = clean_regions(profile.regions) or clean_regions(list(self._settings.regions))
        # Runtime and score limits are search defaults, not safety rules: a sequel that runs ten
        # minutes over still belongs in its collection. No IMDb lookups either: a list would
        # spend twenty of them, and the card that opens shows the score.
        profile = profile.model_copy(
            update={
                "regions": regions,
                "max_runtime_min": None,
                "min_runtime_min": None,
                "min_imdb_rating": None,
            }
        )
        ids, meta = await self._related_ids(kind, media, tmdb_id)
        found = await asyncio.gather(
            *(self._candidate(media, i, regions) for i in ids), return_exceptions=True
        )
        banned = set(hidden or [])
        items: list[dict[str, Any]] = []
        for candidate in found:
            if isinstance(candidate, BaseException):
                # One title TMDB cannot serve must not cost the whole list.
                continue
            title = candidate.title
            ref = TitleRef(media_type=media, tmdb_id=title.tmdb_id)
            baseline = age_baseline(candidate.classifications)
            # A collection part no country rated goes by Nido's AI estimate, when it has one.
            age = (
                baseline.age
                if baseline
                else (candidate.estimate.age if candidate.estimate else None)
            )
            ranked = assess(candidate, profile)
            if ref.key in banned:
                fit = "hidden"
            elif age is not None and age > profile.youngest:
                fit = "age"
            elif ranked is None:
                fit = "unavailable"
            else:
                fit = "ok"
            if kind == "similar" and (fit != "ok" or baseline is None):
                continue
            # A suggestion like any search's: the genres Nido never suggests stay out.
            if kind == "similar" and profile.youngest < ADULT_AGE and never_suggested(title.genres):
                continue
            name, _, _ = title.text(locale)
            items.append(
                {
                    "media_type": media,
                    "tmdb_id": title.tmdb_id,
                    "title": name,
                    "year": title.year,
                    "poster_url": str(title.poster_url) if title.poster_url else None,
                    "fit": fit,
                    "age": age,
                    "current": title.tmdb_id == tmdb_id,
                    "included": bool(ranked and ranked.included),
                }
            )
        if kind == "similar":
            # What the family already pays for first; TMDB's order inside each group.
            items.sort(key=lambda i: not i["included"])
            items = items[:SIMILAR_SIZE]
        names = meta.get("names") or {}
        return {"kind": kind, "name": names.get(locale) or meta.get("name") or None, "items": items}

    async def is_related(self, media_type: str, tmdb_id: int, key: str) -> bool:
        """Whether the title `key` ("movie:12") is on a Collection or Similar list of this title
        that was already loaded: what lets a poster on such a list open its card. It reads the
        cache only, so asking costs nothing."""
        if self._cache is None:
            return False
        media = MediaType(media_type)
        ids: list[int] = []
        hit = await self._cache.cache_get(f"tmdb:related:v1:{media}:{tmdb_id}", DETAILS_TTL)
        if hit is not None:
            ids += hit.data.get("ids") or []
        details = await self._cache.cache_get(
            f"tmdb:details:v3:{media}:{tmdb_id}:{self._settings.language}", DETAILS_TTL
        )
        collection_id = ((details.data if details else {}).get("belongs_to_collection") or {}).get(
            "id"
        )
        if collection_id:
            hit = await self._cache.cache_get(
                f"tmdb:collection:v1:{collection_id}:{self._settings.language}", DETAILS_TTL
            )
            if hit is not None:
                ids += hit.data.get("ids") or []
        return key in {TitleRef(media_type=media, tmdb_id=i).key for i in ids}

    def guidance_links(self, title: str, imdb_id: str | None = None) -> dict[str, Any]:
        """Links to parental guidance sources for one title. Use them to point parents to the
        source; do not claim anything about the content that these links do not support.

        Args:
            title: the title's name.
            imdb_id: the IMDb id (tt...), when known.
        """
        q = quote_plus(title)
        links = {
            "Common Sense Media": f"https://www.commonsensemedia.org/search/{q}",
        }
        # The id lands in a URL path, so only a real IMDb id is used.
        if imdb_id and IMDB_ID.fullmatch(imdb_id):
            links["IMDb Parents Guide"] = f"https://www.imdb.com/title/{imdb_id}/parentalguide"
        return {"links": links, "evidence": "none collected yet; links only"}


def _interleave(lists: list[list[int]]) -> list[int]:
    """Round-robin merge without duplicates, so every region contributes its top titles."""
    seen: set[int] = set()
    out: list[int] = []
    for group in zip_longest(*lists):
        for tmdb_id in group:
            if tmdb_id is not None and tmdb_id not in seen:
                seen.add(tmdb_id)
                out.append(tmdb_id)
    return out


def tag_seen(output: dict[str, Any], seen: list[str]) -> dict[str, Any]:
    """Marks the titles the family has already watched with "seen": true and lists them after the
    new ones, so the model recommends new titles first; the cards keep every title."""
    if not seen:
        return output
    keys = set(seen)

    def tagged(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        marked = [
            {**i, "seen": True} if f"{i.get('media_type')}:{i.get('tmdb_id')}" in keys else i
            for i in items
        ]
        return [i for i in marked if not i.get("seen")] + [i for i in marked if i.get("seen")]

    return {
        **output,
        **{
            f: tagged(output[f]) for f in ("results", "near_misses", "name_misses") if output.get(f)
        },
    }


def _present(ranked: Ranked, regions: list[str], locale: str = "en") -> dict[str, Any]:
    c = ranked.candidate
    t = c.title
    name, synopsis, original = t.text(locale)
    return {
        "title": name,
        # Under the title on the card, when it differs: "Le Petit Prince", "My Neighbor Totoro".
        "original_title": original,
        "media_type": t.media_type,
        "tmdb_id": t.tmdb_id,
        "imdb_id": t.imdb_id,
        "year": t.year,
        # Movie release, or a series' latest episode: what the Find page sorts newest first by.
        "released_on": t.latest_date.isoformat() if t.latest_date else None,
        "runtime_min": t.runtime_min,
        "genres": t.genres,
        "synopsis": synopsis,
        "poster_url": str(t.poster_url) if t.poster_url else None,
        "trailers": t.trailers,
        # The card offers its Collection button only for a movie that belongs to one.
        "collection_id": t.collection_id,
        "imdb": (
            {
                "score": c.rating.score,
                "votes": c.rating.votes,
                "source": c.rating.source,
                "url": str(c.rating.source_url) if c.rating.source_url else None,
                "retrieved_at": c.rating.retrieved_at.isoformat(),
            }
            if c.rating
            else None
        ),
        "age_baseline": (
            ranked.baseline.describe()
            if ranked.baseline and not ranked.baseline.estimated
            else None
        ),
        # The official median, or Nido's AI estimate when no country rated the title.
        "age_baseline_min": ranked.baseline.age if ranked.baseline else None,
        "age_estimate": (
            {
                "age": c.estimate.age,
                "categories": [str(x) for x in c.estimate.categories],
                "model": c.estimate.model,
                "estimated_at": c.estimate.estimated_at.isoformat(),
            }
            if c.estimate and ranked.baseline and ranked.baseline.estimated
            else None
        ),
        "official_classifications": [
            {"value": x.value, "issuer": x.issuer, "country": x.region, "source": x.source}
            for x in c.classifications
        ],
        "where_to_watch": [
            {
                "region": a.region,
                "provider": a.provider_name,
                "service": a.service_key,
                "access": a.access,
                "link": str(a.link) if a.link else None,
                "source": a.source,
                "verified_at": a.verified_at.isoformat(),
            }
            for a in c.availability
            if a.region in regions
        ],
        "included_in_subscriptions": ranked.included,
        "why": ranked.reasons,
        "cautions": ranked.cautions,
        "misses": ranked.misses,
    }
