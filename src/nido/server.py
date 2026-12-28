"""HTTP API for the web app (`nido serve`, the Cloud Run service).

    GET    /api/config                            services, categories, what is enabled
    GET    /api/profile    PUT /api/profile       the family profile
    GET    /api/daily                             today's picks: Find's opening cards, cached a day
    POST   /api/search                            filter panel: deterministic, no model call
    POST   /api/chat                              one turn with the ADK agent
    POST   /api/chat/feedback                     👍/👎 (and a comment) on one answer
    GET    /api/me                                what the caller may see (the Quality page)
    GET    /api/quality                           Nido's owners: the last days' questions
    GET    /api/watchlist                         saved titles
    PUT    /api/watchlist/{media_type}/{tmdb_id}  save or update one
    DELETE /api/watchlist/{media_type}/{tmdb_id}
    GET    /api/titles                            the family's marks: seen, liked, rewatch, banned
    GET    /api/titles/{media_type}/{tmdb_id}     a saved or marked title's full card
    PUT    /api/titles/{media_type}/{tmdb_id}     change some marks on one title
    GET    /api/family                            members of the caller's family
    POST   /api/family/invites                    a new single-use invite link token
    DELETE /api/family/members/{uid}              the owner removes someone, or a member leaves
    POST   /api/invites/{token}                   join the family that made the invite

Every account works on its family's data, never its own: the profile, watchlist and marks belong
to the family. Any verified Google account starts its own family on first sign-in (family id = its
uid, so data saved before families existed stays put), and an invite link moves it into another.

Search and chat count against daily quotas per family (NIDO_MAX_SEARCHES_PER_DAY,
NIDO_MAX_CHAT_TURNS_PER_DAY), kept in the store so restarts do not reset them; past the quota they
answer 429, and below it they report `quota` ({used, limit}). A family whose owner is on
NIDO_ALLOWED_EMAILS has no limit (limit null) and still sees what it used. All other families
together also share a daily cap per kind (NIDO_GLOBAL_*_PER_DAY), and each person a pace per minute
(NIDO_MAX_REQUESTS_PER_MINUTE); those 429s carry Retry-After, the family's own do not.

Today's picks (/api/daily) are one movie search and one series search with the profile's
defaults (movies from 40 minutes, unless the default length asks for shorts), built at most every
12 hours per family; every load in between reads the store's cache.
Time renews them, and so does a change in the children's ages (picks made for an older child must
not wait); other profile edits wait for the next build, so the picks change at a natural pace. As
they are built that rarely, they are free: they count against neither the search quota nor the
usage the family sees. NIDO_MAX_DAILY_BUILDS_PER_DAY bounds the builds all the same; past it the
page gets the newest picks made for a youngest child no older than today's, or none. Marks never
rebuild them: banned and seen titles are dropped when the picks are served, and each build picks a
different handful of the shortlist.

Every chat turn is kept 30 days in the quality log (nido.asklog): the question, who it was for
without names, the tool calls, the reply and its cards, time and models, and what the family did
next (👍/👎, saves and marks on those cards, another question). Only Nido's owners
(NIDO_ALLOWED_EMAILS) read it, on the Quality page.

Banned titles are left out of search and chat by code: the server hands their keys to the
toolbox (and to chat through session state), so the model can neither see nor undo a ban.

Search and chat return the same result shape (agent.tools._present), so the web app renders the
shortlist from tool output, never from the model's text. Chat orders those cards by the answer:
the titles the reply names come first (see chat_cards). Chat sessions live in memory: a cold
start forgets the conversation, not the profile or the watchlist.

The model writes the tool arguments, and a chat message can steer it, so the limits that matter
are code too: the saved profile's children's ages and content to avoid reach the tools through
session state (family_guard), and the chat can narrow a search, never loosen it. Replies lose
every link outside the guidance sources and the tools' own links (safe_links), so neither a
message nor a title's synopsis can make Nido carry a phishing link. Live attacks on the model:
evals/prompt_injection.py.
"""

import asyncio
import logging
import random
import re
import secrets
import unicodedata
from collections import OrderedDict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, HttpUrl, field_validator

from nido.agent.app import APP_NAME, build_app
from nido.agent.budget import LlmBudgetExceededError
from nido.agent.tools import (
    GUARD_STATE_KEY,
    HIDDEN_STATE_KEY,
    LOCALE_STATE_KEY,
    MAX_PENDING,
    PAGE_FILTERS_STATE_KEY,
    SEEN_STATE_KEY,
    Toolbox,
)
from nido.asklog import (
    FOLLOW_UP_WINDOW,
    MAX_COMMENT_CHARS,
    TurnRecorder,
    card_keys,
    family_tag,
    new_log_id,
    summarize,
)
from nido.asklog import present as present_log
from nido.auth import Authenticator, AuthError, FirebaseVerifier, User
from nido.catalog import SERVICES, SERVICES_BY_KEY
from nido.config import Settings, llm_credentials_available
from nido.i18n import LANGUAGE_NAMES, localize_output, message, request_locale
from nido.languages import Languages
from nido.models import (
    ADULT_AGE,
    Ban,
    BanScope,
    EstimatedTitle,
    FamilyProfile,
    FamilyRole,
    GuidanceCategory,
    Invite,
    MediaType,
    Member,
    TitleMark,
    TitleRef,
    WatchlistItem,
)
from nido.ranking import SHORTLIST_SIZE
from nido.store import ALL_FAMILIES, Cached, Store, build_store

log = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 2000
# Firebase Hosting gives up on a Cloud Run request after 60 s; a chat turn stops before that.
CHAT_TURN_SECONDS = 50.0


# Today's picks: how many cards, how many years back they reach, and how long a build is kept.
DAILY_SIZE = 12
DAILY_YEARS = 5
DAILY_TTL = timedelta(hours=12)
# Older picks stay this long, to show when no more builds are left today.
DAILY_KEEP = timedelta(days=2)
DAILY_KINDS = (MediaType.MOVIE, MediaType.TV)
# Movies run from 40 minutes; anything shorter is a Short (the same line Find's type switch draws).
SHORT_MAX_MIN = 40

INVITE_TTL = timedelta(days=7)
MAX_FAMILY_MEMBERS = 8
MAX_CHILDREN = 10
MAX_NICKNAME_CHARS = 24
# Preferred audio and subtitle languages: at most this many each, as language codes ("es", "sv").
MAX_PREFERRED_LANGUAGES = 4
LANGUAGE_CODE = re.compile(r"^[a-z]{2,3}$")
# Genre names reach the model's instructions (the family profile, the page's filters), so only
# what a genre name looks like gets through, and only so many: a profile once took 200,000
# characters of "genre" that went to the model with every question.
MAX_GENRES = 20
GENRE_NAME = re.compile(r"[^\W\d_]+(?:[ &-]+[^\W\d_]+){0,4}")
MAX_GENRE_CHARS = 30
MAX_MOOD_CHARS = 200
MAX_PROFILE_REGIONS = 10
# Posters are TMDB's; the page never loads an image from a host a request names.
POSTER_HOST = "image.tmdb.org"


def clean_genres(names: list[str] | None) -> list[str]:
    """Genre names only ("Comedy", "Sci-Fi & Fantasy", "Ciencia ficción"), at most MAX_GENRES."""
    out = [" ".join(str(n).split()) for n in names or []]
    out = [n for n in out if len(n) <= MAX_GENRE_CHARS and GENRE_NAME.fullmatch(n)]
    return list(dict.fromkeys(out))[:MAX_GENRES]


def tmdb_poster(url: HttpUrl | None) -> HttpUrl | None:
    return url if url is not None and url.scheme == "https" and url.host == POSTER_HOST else None


Genres = Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=50)]


class AgeEstimateRequest(BaseModel):
    """The titles a search held back because no country rated them ("age_pending")."""

    items: list[TitleRef] = Field(min_length=1, max_length=MAX_PENDING)
    watching: list[int] | None = Field(default=None, max_length=MAX_CHILDREN)


class SearchRequest(BaseModel):
    media_type: MediaType = MediaType.MOVIE
    genres: Genres = Field(default_factory=list)
    # Genres to leave out: a title with any of them is dropped, e.g. Animation but not Comedy.
    exclude_genres: Genres = Field(default_factory=list)
    # True: a title needs every genre in `genres` (Comedy and Romance), not just one of them.
    match_all_genres: bool = False
    max_runtime_min: int | None = Field(default=None, ge=1, le=600)
    # Shortest runtime, the lower end of Find's length range; no profile default.
    min_runtime_min: int | None = Field(default=None, ge=1, le=600)
    min_imdb_rating: float | None = Field(default=None, ge=0, le=10)
    avoid: list[GuidanceCategory] | None = None
    regions: list[Annotated[str, Field(max_length=8)]] | None = Field(default=None, max_length=20)
    # Earliest release year (series: latest episode); the Find page sends five years back.
    released_since: int | None = Field(default=None, ge=1900, le=2100)
    # Who is watching: positions in the profile's children; left out or empty = the whole family.
    watching: list[int] | None = Field(default=None, max_length=MAX_CHILDREN)

    @field_validator("genres", "exclude_genres")
    @classmethod
    def _genre_names(cls, names: list[str]) -> list[str]:
        return clean_genres(names)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    session_id: str | None = Field(default=None, max_length=128)
    watching: list[int] | None = Field(default=None, max_length=MAX_CHILDREN)
    # The filters set on the Find page when the question was asked. The question and the filters
    # are one search: the model starts from them, and they find the cards when it searches nothing.
    filters: SearchRequest | None = None


class ChatFeedback(BaseModel):
    log_id: str = Field(min_length=1, max_length=64)
    # None takes the rating back.
    rating: Literal["up", "down"] | None
    comment: str | None = Field(default=None, max_length=2000)


# Questions the Quality page lists at once, newest first.
MAX_QUALITY_ITEMS = 300


class WatchlistUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    year: int | None = Field(default=None, ge=1870, le=2200)
    poster_url: HttpUrl | None = None

    @field_validator("poster_url")
    @classmethod
    def _poster(cls, url: HttpUrl | None) -> HttpUrl | None:
        return tmdb_poster(url)


class BanRequest(BaseModel):
    scope: BanScope
    # For scope "age": the youngest child's age at which the ban lifts. Left out, it is the
    # title's age baseline when that is above the youngest, else the start of the next age range.
    until_age: int | None = Field(default=None, ge=1, le=17)
    baseline_age: int | None = Field(default=None, ge=0, le=18)


OPPOSITE_MARKS = (("liked_adults", "disliked_adults"), ("liked_child", "disliked_child"))
MARK_FLAGS = ("seen", "liked_adults", "liked_child", "disliked_adults", "disliked_child", "rewatch")


class MarkUpdate(BaseModel):
    """Only the fields sent change; `"ban": null` lifts a ban."""

    name: str = Field(min_length=1, max_length=300)
    year: int | None = Field(default=None, ge=1870, le=2200)
    poster_url: HttpUrl | None = None
    seen: bool | None = None
    liked_adults: bool | None = None
    liked_child: bool | None = None
    disliked_adults: bool | None = None
    disliked_child: bool | None = None
    rewatch: bool | None = None
    ban: BanRequest | None = None

    @field_validator("poster_url")
    @classmethod
    def _poster(cls, url: HttpUrl | None) -> HttpUrl | None:
        return tmdb_poster(url)


# Where an age range starts: 0-6, 7-9, 10-12, 13-15, 16-17. At 18 a child counts as an adult, so
# an age ban lifts at 17 at the latest; for a 17-year-old only a ban at every age makes sense.
AGE_RANGE_STARTS = (7, 10, 13, 16)
MAX_CHILD_AGE = 17


def default_ban_until(youngest: int, baseline_age: int | None) -> int:
    if baseline_age is not None and baseline_age > youngest:
        return min(baseline_age, MAX_CHILD_AGE)
    return next((a for a in AGE_RANGE_STARTS if a > youngest), MAX_CHILD_AGE)


def present_mark(mark: TitleMark, profile: FamilyProfile | None) -> dict[str, Any]:
    youngest = profile.youngest if profile else 0
    return {
        **mark.model_dump(mode="json"),
        "key": mark.title.key,
        "ban_active": bool(mark.ban and mark.ban.active(youngest)),
    }


def hidden_keys(marks: list[TitleMark], profile: FamilyProfile) -> list[str]:
    """Titles Nido must not suggest: an active "Don't suggest", or one the adults or the child
    marked as not liked."""
    return [
        m.title.key
        for m in marks
        if (m.ban and m.ban.active(profile.youngest)) or m.disliked_adults or m.disliked_child
    ]


# Every list of cards an output may carry; "age_pending" holds the unrated titles the page asks
# Nido to estimate after the cards show.
CARD_FIELDS = ("results", "near_misses", "name_misses", "age_pending")


def with_marks(
    output: dict[str, Any] | None, marks: list[TitleMark], profile: FamilyProfile | None
) -> dict[str, Any] | None:
    """Search output with each title's marks attached, so cards show them without a lookup."""
    if not output:
        return output
    by_key = {m.title.key: m for m in marks}

    def mark_of(item: dict[str, Any]) -> dict[str, Any] | None:
        key = f"{item.get('media_type')}:{item.get('tmdb_id')}"
        return present_mark(by_key[key], profile) if key in by_key else None

    return {
        **output,
        **{
            field: [{**item, "mark": mark_of(item)} for item in output.get(field) or []]
            for field in CARD_FIELDS
            if field in output
        },
    }


def estimated_from_cards(output: dict[str, Any] | None) -> list[EstimatedTitle]:
    """The cards in a search's output whose age is Nido's AI estimate, for the family's list."""
    now = datetime.now(UTC)
    found: dict[str, EstimatedTitle] = {}
    for field in ("results", "near_misses", "name_misses"):
        for item in (output or {}).get(field) or []:
            estimate = item.get("age_estimate")
            if not estimate:
                continue
            item_ref = TitleRef(media_type=item["media_type"], tmdb_id=item["tmdb_id"])
            found[item_ref.key] = EstimatedTitle(
                title=item_ref,
                name=item.get("title") or "",
                year=item.get("year"),
                poster_url=item.get("poster_url"),
                age=estimate["age"],
                categories=estimate.get("categories") or [],
                estimated_at=estimate["estimated_at"],
                noted_at=now,
            )
    return list(found.values())


def normalize_profile(profile: FamilyProfile) -> FamilyProfile:
    regions = list(dict.fromkeys(r.strip().upper() for r in profile.regions if r.strip()))
    if not regions or any(len(r) != 2 or not r.isalpha() for r in regions):
        raise HTTPException(422, "regions must be two-letter country codes, e.g. SE")
    if len(profile.children_ages) > MAX_CHILDREN:
        raise HTTPException(422, f"a family profile has at most {MAX_CHILDREN} children")
    if any(a < 0 or a > ADULT_AGE for a in profile.children_ages):
        raise HTTPException(422, f"children's ages must be between 0 and {ADULT_AGE} (adult)")
    if len(regions) > MAX_PROFILE_REGIONS:
        raise HTTPException(422, f"a family profile has at most {MAX_PROFILE_REGIONS} regions")
    for name, low, high in (("max_runtime_min", 1, 600), ("min_runtime_min", 1, 600)):
        value = getattr(profile, name)
        if value is not None and not low <= value <= high:
            raise HTTPException(422, f"{name} must be between {low} and {high}")
    if profile.min_imdb_rating is not None and not 0 <= profile.min_imdb_rating <= 10:
        raise HTTPException(422, "min_imdb_rating must be between 0 and 10")
    names = [" ".join(n.split())[:MAX_NICKNAME_CHARS] for n in profile.children_names]
    names = (names + [""] * len(profile.children_ages))[: len(profile.children_ages)]
    for name in ("audio_languages", "subtitle_languages"):
        codes = getattr(profile, name)
        if len(codes) > MAX_PREFERRED_LANGUAGES:
            raise HTTPException(422, f"{name} has at most {MAX_PREFERRED_LANGUAGES} languages")
        if any(not LANGUAGE_CODE.match(c) for c in codes):
            raise HTTPException(422, f"{name} must be language codes, e.g. es")
    return profile.model_copy(
        update={
            "children_names": names if any(names) else [],
            "regions": regions,
            "services": [s for s in dict.fromkeys(profile.services) if s in SERVICES_BY_KEY],
            "preferred_genres": clean_genres(profile.preferred_genres),
            "mood": " ".join((profile.mood or "").split())[:MAX_MOOD_CHARS] or None,
            "audio_languages": list(dict.fromkeys(profile.audio_languages)),
            "subtitle_languages": list(dict.fromkeys(profile.subtitle_languages)),
        }
    )


def _age_text(age: int) -> str:
    return f"{ADULT_AGE}+ (adult)" if age >= ADULT_AGE else str(age)


def watching_ages(profile: FamilyProfile, watching: list[int] | None) -> list[int]:
    try:
        return profile.watching(watching)
    except IndexError as exc:
        raise HTTPException(422, "watching names a child the profile does not have") from exc


def describe_family(profile: FamilyProfile | None, watching: list[int] | None = None) -> str:
    """What the agent may know about the family: ages and preferences, nothing identifying (the
    children's nicknames stay out)."""
    if profile is None:
        return ""
    services = ", ".join(SERVICES_BY_KEY[s].name for s in profile.services if s in SERVICES_BY_KEY)
    ages = sorted(profile.children_ages)
    lines = [f"- Children's ages: {', '.join(_age_text(a) for a in ages)}"]
    viewers = sorted(profile.watching(watching))
    if viewers != ages:
        lines.append(
            f"- Watching this time: only the {'children' if len(viewers) > 1 else 'child'} aged "
            f"{', '.join(_age_text(a) for a in viewers)}; search for these ages"
        )
    lines += [
        f"- Subscribed services (keys for find_titles): {', '.join(profile.services) or 'none'}"
        + (f" ({services})" if services else ""),
        f"- Catalog regions: {', '.join(profile.regions)}",
    ]
    # Cleaned here too: a profile saved before the limits existed is read as it was stored.
    if genres := clean_genres(profile.preferred_genres):
        lines.append(f"- Preferred genres: {', '.join(genres)}")
    if profile.avoid_categories:
        lines.append(f"- Content to avoid: {', '.join(profile.avoid_categories)}")
    if profile.max_runtime_min:
        lines.append(f"- Longest runtime: {profile.max_runtime_min} min")
    if profile.min_imdb_rating is not None:
        lines.append(f"- Lowest IMDb score: {profile.min_imdb_rating}")
    return "\n".join(lines)


# Tools whose output the web app shows as title cards.
TITLE_TOOLS = ("find_titles", "look_up_title")
# The server's own search of a short question as a title's name, as the quality log names it.
NAME_SEARCH = "title_search"
# The model's turn has already taken its time when this is awaited; hosting cuts at 60 s.
NAME_SEARCH_SECONDS = 8


def _find_titles_outputs(event: Any) -> list[dict[str, Any]]:
    out = []
    for response in event.get_function_responses() or []:
        output = response.response
        # A tool that raised comes back as {"error": ...}: no cards in it, so it must not
        # replace the turn's cards (the page reads `regions` and `results` from them).
        if response.name in TITLE_TOOLS and isinstance(output, dict) and "results" in output:
            out.append({"regions": [], **output})
    return out


# As many cards as the filters show, so Ask Nido never hides picks the search returned.
MAX_CARDS = SHORTLIST_SIZE
# Chat sessions whose titles are remembered for the cards; the sessions themselves live in memory
# too, so this only has to outlast a conversation.
MAX_REMEMBERED_SESSIONS = 500
# Titles one family may keep on its watchlist, and titles it may mark: far more than a family
# uses, and an end to what one account can store.
MAX_SAVED_TITLES = 1000


def _key(item: dict[str, Any]) -> str:
    return f"{item.get('media_type')}:{item.get('tmdb_id')}"


def _normalized(text: str) -> str:
    """Lowercase words separated by single spaces: "WALL·E" and "Wall-E" both become "wall e"."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(re.findall(r"[^\W_]+", text.lower()))


def titles_named(reply: str, known: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The known titles the reply names, in the order it names them. A name inside a longer one
    it also matched ("Toy Story" in "Toy Story 4") does not count on its own."""
    text = f" {_normalized(reply)} "
    spans: list[tuple[int, int, dict[str, Any]]] = []
    for item in known:
        name = _normalized(str(item.get("title") or ""))
        if not name:
            continue
        at = text.find(f" {name} ")
        if at >= 0:
            spans.append((at, at + len(name) + 2, item))
    spans.sort(key=lambda s: (s[0], s[0] - s[1]))
    named: list[dict[str, Any]] = []
    for start, end, item in spans:
        inside = any(s <= start and end <= e and (s, e) != (start, end) for s, e, _ in spans)
        if not inside and all(_key(n) != _key(item) for n in named):
            named.append(item)
    return named


def chat_cards(
    reply: str, output: dict[str, Any] | None, known: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    """The shortlist the web app shows after a chat turn, so the cards follow the answer: the
    titles the reply recommends come first, in its order, then the rest of this turn's search.
    `known` holds every title the tools returned in this conversation, so an answer drawn from an
    earlier search still gets its cards. Only tool output becomes a card, never the model's text.
    """
    named = titles_named(reply, list(known.values()))
    if not named:
        return output
    picked = {_key(n) for n in named}
    rest = [r for r in (output or {}).get("results") or [] if _key(r) not in picked]
    base = output or {"regions": [], "attribution": ""}
    # Near misses only show when nothing fits, and a named title that fits replaces them.
    fits = [n for n in named if not n.get("misses")]
    if fits:
        return {**base, "results": (fits + rest)[:MAX_CARDS], "near_misses": []}
    return {**base, "results": rest[:MAX_CARDS], "near_misses": named[:MAX_CARDS]}


# A question this short may be a title's name ("eva y beba", "totoro"), so it is searched as one
# too, whatever the model makes of it.
MAX_NAME_WORDS = 6
# Matches by name that do not fit, shown folded above the cards.
MAX_NAME_MISSES = 5


def may_be_a_name(question: str) -> bool:
    return 0 < len(question.split()) <= MAX_NAME_WORDS


def with_named_first(
    cards: dict[str, Any] | None, named: dict[str, Any] | None
) -> dict[str, Any] | None:
    """The turn's cards with the titles named like the question ahead of them (a title that
    fits by name replaces near misses, as in chat_cards), and with the matches by name that do
    not fit the family or the page's filters in "name_misses", which the page folds away."""
    found = (named or {}).get("results") or []
    missing = [*((named or {}).get("name_misses") or []), *((cards or {}).get("name_misses") or [])]
    if not found and not missing:
        return cards
    base = cards or {"regions": (named or {}).get("regions") or [], "attribution": ""}
    out = dict(base)
    if found:
        picked = {_key(n) for n in found}
        rest = [r for r in base.get("results") or [] if _key(r) not in picked]
        out.update(results=(found + rest)[:MAX_CARDS], near_misses=[], by_name=True)
    shown = {_key(r) for r in out.get("results") or []}
    folded: dict[str, dict[str, Any]] = {}
    for item in missing:
        if _key(item) not in shown:
            folded.setdefault(_key(item), item)
    out["name_misses"] = list(folded.values())[:MAX_NAME_MISSES]
    out.setdefault("results", [])
    return out


def daily_key(family: str, profile: FamilyProfile, locale: str = "en") -> str:
    """Cache key of a family's picks. Other profile edits wait for the next build, but the
    children's ages are in it: picks made for an older child must not wait 12 hours. So is the
    page's language, since the picks carry titles and synopses in it."""
    ages = "-".join(str(a) for a in sorted(profile.children_ages))
    return f"daily2:{family}:{ages}:{locale}"


def daily_request(kind: MediaType, profile: FamilyProfile, today: date) -> SearchRequest:
    """The search behind one type's picks: what Find opens on for this profile. Movies start at
    40 minutes, so a 15-minute special is not handed out as a film; only a family whose default
    length is 40 minutes or less gets shorts, up to that length. Series have no minimum."""
    request = SearchRequest(media_type=kind, released_since=today.year - DAILY_YEARS)
    wants_shorts = bool(profile.max_runtime_min) and profile.max_runtime_min <= SHORT_MAX_MIN
    if kind is MediaType.MOVIE and not wants_shorts:
        request.min_runtime_min = SHORT_MAX_MIN
    return request


def daily_picks(
    built: dict[str, list[dict[str, Any]]],
    *,
    family: str,
    built_at: datetime,
    skip: set[str],
    size: int = DAILY_SIZE,
) -> list[dict[str, Any]]:
    """Today's handful from each type's shortlist, movies and series taking turns.

    `built` holds each type's ranked shortlist. Titles in `skip` (banned or already seen) are
    left out, so a mark shows on the next load without a rebuild. The same family and build always
    pick the same titles; another build picks another handful, kept in ranking order and leaning
    to the top of the shortlist."""
    rng = random.Random(f"{family}:{built_at.isoformat()}")
    lists = []
    for kind in DAILY_KINDS:
        pool = [r for r in built.get(kind.value) or [] if _key(r) not in skip]
        chosen = sorted(rng.sample(range(len(pool)), min(len(pool), size)))
        lists.append([pool[i] for i in chosen])
    # Half of each, the rest filled from whichever type has more.
    share = [min(len(lst), size // len(lists)) for lst in lists]
    spare = size - sum(share)
    for i, lst in enumerate(lists):
        extra = min(spare, len(lst) - share[i])
        share[i] += extra
        spare -= extra
    taken = [lst[:n] for lst, n in zip(lists, share, strict=True)]
    longest = max((len(t) for t in taken), default=0)
    return [t[i] for i in range(longest) for t in taken if i < len(t)]


def describe_filters(filters: SearchRequest | None) -> str:
    """The Find page's filters as find_titles arguments, for the model to start from. Only what
    the family set: a filter left on "any" is not listed."""
    if filters is None:
        return ""
    chosen: dict[str, Any] = {"media_type": filters.media_type.value}
    for field in (
        "genres",
        "exclude_genres",
        "match_all_genres",
        "min_runtime_min",
        "max_runtime_min",
        "min_imdb_rating",
        "released_since",
    ):
        value = getattr(filters, field)
        if value:
            chosen[field] = value
    return "; ".join(f"{name}: {value}" for name, value in chosen.items())


def page_filters(filters: SearchRequest | None) -> dict[str, Any] | None:
    """The same filters for find_titles itself, which applies whatever the model leaves out."""
    if filters is None:
        return None
    fields = ("genres", "exclude_genres", "match_all_genres", "min_runtime_min")
    fields += ("max_runtime_min", "min_imdb_rating", "released_since")
    chosen = {name: value for name in fields if (value := getattr(filters, name))}
    return {"media_type": filters.media_type.value, **chosen}


def _has_cards(cards: dict[str, Any] | None) -> bool:
    return bool(cards and (cards.get("results") or cards.get("near_misses")))


def _final_text(event: Any) -> str:
    if not event.is_final_response() or not event.content or not event.content.parts:
        return ""
    return "".join(p.text or "" for p in event.content.parts if not getattr(p, "thought", False))


def family_guard(
    profile: FamilyProfile | None, watching: list[int] | None = None
) -> dict[str, Any]:
    """The saved profile's limits the tools enforce whatever the chat says (agent.tools). With
    some children picked as watching, only their ages count: the chat can narrow, not widen."""
    if profile is None:
        return {}
    return {
        "children_ages": profile.watching(watching),
        "avoid": [c.value for c in profile.avoid_categories],
        "services": [s for s in profile.services if s in SERVICES_BY_KEY],
    }


def log_viewers(profile: FamilyProfile | None, watching: list[int] | None) -> dict[str, Any]:
    """Who a question was for, as the quality log keeps it: nothing that names anyone."""
    if profile is None:
        return {}
    return {
        "ages": sorted(profile.watching(watching)),
        "family_ages": sorted(profile.children_ages),
        "avoid": [c.value for c in profile.avoid_categories],
        "services": list(profile.services),
        "regions": list(profile.regions),
        "genres": list(profile.preferred_genres),
    }


# Hosts the reply may link to: guidance and metadata sources. Links the tools returned (streaming
# offers, IMDb pages) are allowed too. Anything else is dropped: the chat text and the titles'
# synopses are not ours, so a reply could otherwise carry a phishing link ("verify your Netflix
# account at ...") under Nido's name.
LINK_HOSTS = (
    "commonsensemedia.org",
    "imdb.com",
    "themoviedb.org",
    "justwatch.com",
)
_MD_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]*)\)")
_URL = re.compile(r"\b(?:https?://|www\.)[^\s<>()\[\]]+", re.IGNORECASE)


def _host(url: str) -> str | None:
    """The host a browser would open, or None for a URL that hides it behind userinfo
    ("https://imdb.com:80@evil.example/") or has none."""
    if not re.match(r"^https?://", url, flags=re.IGNORECASE):
        url = "https://" + url
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if "@" in parts.netloc or not parts.hostname:
        return None
    return parts.hostname.rstrip(".")


def _tool_links(known: dict[str, dict[str, Any]]) -> set[str]:
    links: set[str] = set()
    for item in known.values():
        for offer in item.get("where_to_watch") or []:
            if offer.get("link"):
                links.add(str(offer["link"]))
        if (item.get("imdb") or {}).get("url"):
            links.add(str(item["imdb"]["url"]))
    return links


def safe_links(reply: str, known: dict[str, dict[str, Any]]) -> str:
    """The reply with every link the app cannot vouch for removed (see LINK_HOSTS)."""
    allowed = _tool_links(known)

    def ok(url: str) -> bool:
        url = url.rstrip(".,;:!?")
        host = _host(url)
        if host is None:
            return False
        return url in allowed or any(host == h or host.endswith("." + h) for h in LINK_HOSTS)

    def markdown(m: re.Match[str]) -> str:
        return m.group(0) if ok(m.group(2)) else m.group(1)

    def bare(m: re.Match[str]) -> str:
        return m.group(0) if ok(m.group(0)) else "[link removed]"

    # Markdown links first; bare URLs are then checked outside the links that were kept.
    parts = re.split(r"(\[[^\]]*\]\([^)\s]*\))", _MD_LINK.sub(markdown, reply))
    return "".join(p if _MD_LINK.fullmatch(p) else _URL.sub(bare, p) for p in parts)


def create_app(
    settings: Settings | None = None,
    *,
    store: Store | None = None,
    toolbox: Any | None = None,
    runner: Any | None = None,
    authenticator: Authenticator | None = None,
    languages: Languages | None = None,
) -> FastAPI:
    settings = settings or Settings()
    store = store or build_store(
        settings.store, project=settings.gcp_project, database=settings.firestore_database
    )
    toolbox = toolbox or Toolbox(settings, cache=store)
    languages = languages or Languages(settings, store)
    if authenticator is None:
        verifier = (
            FirebaseVerifier(settings.firebase_project, settings.allowed_emails)
            if settings.auth == "firebase" and settings.firebase_project
            else None
        )
        authenticator = Authenticator(settings.auth, verifier)
    if runner is None and llm_credentials_available() and settings.max_llm_calls > 0:
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService

        runner = Runner(app=build_app(settings, toolbox), session_service=InMemorySessionService())
    limits = {
        "chat": settings.max_chat_turns_per_day,
        "search": settings.max_searches_per_day,
        "related": settings.max_related_per_day,
        "details": settings.max_details_per_day,
        "daily": settings.max_daily_builds_per_day,
    }
    global_limits = {
        "chat": settings.global_chat_turns_per_day,
        "search": settings.global_searches_per_day,
        "related": settings.global_related_per_day,
        "details": settings.global_details_per_day,
        "daily": settings.global_daily_builds_per_day,
    }
    # Requests per user in the current minute; one instance serves everyone, so memory is enough.
    pace: dict[str, Any] = {"minute": None, "counts": {}}
    # Per chat session: every title the tools returned, by key, so later answers get cards.
    session_titles: OrderedDict[tuple[str, str], dict[str, dict[str, Any]]] = OrderedDict()
    # Per family tag: its last answer (log id, time, card keys), so saves and marks on those cards
    # and the next question are noted as reactions to it. In memory: a cold start only loses that.
    recent_asks: OrderedDict[str, dict[str, Any]] = OrderedDict()

    # No interactive docs and no schema: the API is the web app's own, not a public one.
    app = FastAPI(title="Nido", docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(AuthError)
    async def _auth_error(_: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    async def current_user(authorization: Annotated[str | None, Header()] = None) -> User:
        return await authenticator(authorization)

    CurrentUser = Annotated[User, Depends(current_user)]

    async def page_locale(x_nido_locale: Annotated[str | None, Header()] = None) -> str:
        """The web app's page language (es, en or pt); English for any other client."""
        return request_locale(x_nido_locale)

    PageLocale = Annotated[str, Depends(page_locale)]

    async def steady_pace(user: CurrentUser, locale: PageLocale) -> None:
        if user.allowed:
            return
        minute = datetime.now(UTC).replace(second=0, microsecond=0)
        if pace["minute"] != minute:
            pace.update(minute=minute, counts={})
        used = pace["counts"].get(user.uid, 0)
        if used >= settings.max_requests_per_minute:
            raise HTTPException(429, message("too_fast", locale), headers={"Retry-After": "60"})
        pace["counts"][user.uid] = used + 1

    async def current_member(user: CurrentUser) -> Member:
        member = await store.get_member(user.uid)
        if member is None:
            # Anyone signed in starts a family of their own; the daily quotas bound what it costs.
            member = Member(
                uid=user.uid,
                family_id=user.uid,
                email=user.email,
                role=FamilyRole.OWNER,
                joined_at=datetime.now(UTC),
            )
            await store.put_member(member)
        return member

    CurrentMember = Annotated[Member, Depends(current_member)]

    async def current_family(member: CurrentMember) -> str:
        return member.family_id

    Family = Annotated[str, Depends(current_family)]

    async def find(
        profile: FamilyProfile, request: SearchRequest, marks: list[TitleMark], locale: str
    ) -> dict[str, Any]:
        try:
            return await toolbox.search(
                media_type=request.media_type.value,
                children_ages=watching_ages(profile, request.watching),
                services=profile.services,
                genres=request.genres,
                exclude_genres=request.exclude_genres,
                match_all_genres=request.match_all_genres,
                prefer_genres=profile.preferred_genres,
                # The profile's limits are defaults: a field the request sends, even null for
                # "any", wins; one it leaves out falls back to the profile.
                max_runtime_min=(
                    request.max_runtime_min
                    if "max_runtime_min" in request.model_fields_set
                    else profile.max_runtime_min
                ),
                min_runtime_min=request.min_runtime_min,
                min_imdb_rating=(
                    request.min_imdb_rating
                    if "min_imdb_rating" in request.model_fields_set
                    else profile.min_imdb_rating
                ),
                avoid=[
                    c.value
                    for c in (
                        request.avoid if request.avoid is not None else profile.avoid_categories
                    )
                ],
                regions=request.regions or profile.regions,
                released_since=request.released_since,
                hidden=hidden_keys(marks, profile),
                locale=locale,
            )
        except RuntimeError as exc:  # missing TMDB token
            raise HTTPException(503, str(exc)) from exc
        except httpx.HTTPError as exc:
            log.warning("search failed: %s", exc)
            raise HTTPException(502, message("source_down", locale)) from exc

    async def named_like(
        question: str,
        profile: FamilyProfile,
        request: ChatRequest,
        hidden: list[str],
        locale: str,
        family: str,
    ) -> dict[str, Any] | None:
        """Titles named like the question, in any language, that fit the family; None when the
        sources fail (the model's own search still answers)."""
        try:
            return await toolbox.look_up(
                question,
                watching_ages(profile, request.watching),
                profile.services,
                avoid=[c.value for c in profile.avoid_categories],
                regions=profile.regions,
                hidden=hidden,
                locale=locale,
                named_only=True,
                page_media_type=request.filters.media_type.value if request.filters else None,
                # A match no country rated gets its AI age estimate, so it lands where it fits.
                spend=await estimate_spend(family),
            )
        except (RuntimeError, httpx.HTTPError) as exc:
            log.warning("title search failed: %s", exc)
            return None

    async def estimate_spend(family: str) -> Any:
        """Counts one new AI age estimate against the family's daily share; owners on
        NIDO_ALLOWED_EMAILS have none. The shared budget is counted in nido.age_estimate."""
        owner = await store.get_member(family)
        unlimited = bool(owner and owner.email and owner.email.lower() in settings.allowed_emails)

        async def spend() -> bool:
            limit = None if unlimited else settings.max_family_age_estimates_per_day
            today = datetime.now(UTC).date()
            return await store.take_quota(family, "age_estimates", today, limit) is not None

        return spend

    async def note_estimates(family: str, found: list[EstimatedTitle]) -> None:
        """Adds titles Nido estimated an age for to the family's list; a store problem never
        fails the search that found them."""
        if not found:
            return
        try:
            noted = {i.title.key for i in await store.list_estimated(family)}
            await asyncio.gather(
                *(store.put_estimated(family, i) for i in found if i.title.key not in noted)
            )
        except Exception as exc:
            log.warning("could not note AI age estimates: %s", exc)

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/api/config")
    async def config(locale: PageLocale) -> dict[str, Any]:
        return {
            "services": [{"key": s.key, "name": s.name} for s in SERVICES],
            "categories": [c.value for c in GuidanceCategory if c is not GuidanceCategory.OTHER],
            "default_regions": list(settings.regions),
            "chat_enabled": runner is not None,
            "languages_enabled": languages.enabled,
            "auth": authenticator.mode,
            "attribution": message("attribution", locale),
        }

    @app.get("/api/profile")
    async def get_profile(family: Family) -> dict[str, Any]:
        profile = await store.get_profile(family)
        return {"profile": profile.model_dump(mode="json") if profile else None}

    @app.put("/api/profile")
    async def put_profile(profile: FamilyProfile, family: Family) -> dict[str, Any]:
        profile = normalize_profile(profile)
        await store.put_profile(family, profile)
        return {"profile": profile.model_dump(mode="json")}

    async def spend(
        family: str, kind: str
    ) -> tuple[Literal["family", "everyone"] | None, dict[str, int | None]]:
        """Counts one request against the family's daily quota and then the cap all families
        share: which of them refused it, if any, and the family's {used today, limit or None}."""
        # The family id is its owner's uid; owners on NIDO_ALLOWED_EMAILS have no limit.
        owner = await store.get_member(family)
        unlimited = bool(owner and owner.email and owner.email.lower() in settings.allowed_emails)
        limit = None if unlimited else limits[kind]
        today = datetime.now(UTC).date()
        used = await store.take_quota(family, kind, today, limit)
        quota = {"used": used, "limit": limit}
        if used is None:
            return "family", quota
        # The family first: requests past its own quota must not eat into everyone's.
        if not unlimited and (
            await store.take_quota(ALL_FAMILIES, kind, today, global_limits[kind]) is None
        ):
            return "everyone", quota
        return None, quota

    async def take_quota(family: str, kind: str, locale: str) -> dict[str, int | None]:
        """`spend`, answering 429 when it is refused."""
        refused, quota = await spend(family, kind)
        if refused == "family":
            raise HTTPException(429, message(f"over_limit_{kind}", locale, limit=quota["limit"]))
        if refused == "everyone":
            now = datetime.now(UTC)
            midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            raise HTTPException(
                429,
                message("over_limit_everyone", locale),
                headers={"Retry-After": str(int((midnight - now).total_seconds()) + 1)},
            )
        return quota

    async def remember_picks(family: str, profile: FamilyProfile, locale: str, key: str) -> None:
        """Notes the cache key of the family's newest picks for this youngest age, newest last."""
        index = f"daily2:{family}:recent:{locale}"
        hit = await store.cache_get(index, DAILY_KEEP)
        youngest = str(profile.youngest)
        recent = {age: k for age, k in (hit.data if hit else {}).items() if age != youngest}
        await store.cache_put(index, {**recent, youngest: key}, DAILY_KEEP)

    async def safe_picks(family: str, profile: FamilyProfile, locale: str) -> Cached | None:
        """The newest picks still kept that suit the family's ages now. Every age rule goes by the
        youngest child, so picks made for a youngest of the same age or below are safe."""
        hit = await store.cache_get(f"daily2:{family}:recent:{locale}", DAILY_KEEP)
        for age, key in reversed((hit.data if hit else {}).items()):
            if int(age) <= profile.youngest and (picks := await store.cache_get(key, DAILY_KEEP)):
                return picks
        return None

    async def require_profile(family: str) -> FamilyProfile:
        profile = await store.get_profile(family)
        if profile is None:
            raise HTTPException(409, "set up the family profile first")
        return profile

    @app.get("/api/daily")
    async def daily(family: Family, locale: PageLocale) -> dict[str, Any]:
        """Today's picks for the whole family, built at most every 12 hours and free. Out of
        builds, the newest picks that suit the children's ages, or no picks at all."""
        profile = await require_profile(family)
        today = datetime.now(UTC).date()
        key = daily_key(family, profile, locale)
        marks = await store.list_marks(family)
        hidden = hidden_keys(marks, profile)
        hit = await store.cache_get(key, DAILY_TTL)
        if hit is None and (await spend(family, "daily"))[0]:
            hit = await safe_picks(family, profile, locale) or Cached({}, datetime.now(UTC))
        if hit is not None:
            built, built_at = hit.data, hit.retrieved_at
        else:
            found = await asyncio.gather(
                *(
                    find(profile, daily_request(kind, profile, today), marks, locale)
                    for kind in DAILY_KINDS
                )
            )
            built = {
                "regions": found[0].get("regions") or profile.regions,
                "attribution": found[0].get("attribution"),
                **{
                    kind.value: output.get("results") or []
                    for kind, output in zip(DAILY_KINDS, found, strict=True)
                },
            }
            built_at = await store.cache_put(key, built, DAILY_KEEP)
            await remember_picks(family, profile, locale, key)
        seen = {m.title.key for m in marks if m.seen}
        picks = daily_picks(built, family=family, built_at=built_at, skip={*hidden, *seen})
        output = with_marks(
            {
                "regions": built.get("regions") or profile.regions,
                "results": picks,
                "near_misses": [],
                "attribution": built.get("attribution") or "",
            },
            marks,
            profile,
        )
        return {
            **(localize_output(output, locale) or {}),
            "day": today.isoformat(),
        }

    @app.post("/api/search", dependencies=[Depends(steady_pace)])
    async def search(request: SearchRequest, family: Family, locale: PageLocale) -> dict[str, Any]:
        profile = await require_profile(family)
        watching_ages(profile, request.watching)  # 422 before it counts against the quota
        quota = await take_quota(family, "search", locale)
        marks = await store.list_marks(family)
        found = with_marks(await find(profile, request, marks, locale), marks, profile) or {}
        await note_estimates(family, estimated_from_cards(found))
        return {**(localize_output(found, locale) or {}), "quota": quota}

    @app.post("/api/chat", dependencies=[Depends(steady_pace)])
    async def chat(
        request: ChatRequest, user: CurrentUser, family: Family, locale: PageLocale
    ) -> dict[str, Any]:
        if runner is None:
            raise HTTPException(503, "chat is off: no model credentials on the server")
        profile = await store.get_profile(family)
        if profile is not None:
            watching_ages(profile, request.watching)  # 422 before it counts against the quota
        quota = await take_quota(family, "chat", locale)
        from google.genai import types

        marks = await store.list_marks(family)
        sessions = runner.session_service
        session = None
        if request.session_id:
            session = await sessions.get_session(
                app_name=APP_NAME, user_id=user.uid, session_id=request.session_id
            )
        if session is None:
            session = await sessions.create_session(app_name=APP_NAME, user_id=user.uid)

        reply: list[str] = []
        results: dict[str, Any] | None = None
        hidden = hidden_keys(marks, profile) if profile else []
        known = session_titles.setdefault((user.uid, session.id), {})
        # A title banned after an earlier search in this chat must not come back as a card.
        for key in hidden:
            known.pop(key, None)
        session_titles.move_to_end((user.uid, session.id))
        while len(session_titles) > MAX_REMEMBERED_SESSIONS:
            (old_user, old_session), _ = session_titles.popitem(last=False)
            # The chat itself goes too: sessions live in this one instance's memory, and every
            # question without a session id starts a new one.
            forget = getattr(sessions, "delete_session", None)
            if forget is not None:
                await forget(app_name=APP_NAME, user_id=old_user, session_id=old_session)
        note = None
        recorder = TurnRecorder()
        log_id = new_log_id()
        previous = recent_asks.get(family_tag(family))
        if previous and datetime.now(UTC) - previous["at"] > FOLLOW_UP_WINDOW:
            previous = None
        outcome, failure, text, cards = "ok", None, "", None
        from_filters = False
        # Runs beside the model's turn: a name finds its titles even when the model takes the
        # words for something else or looks among series for a movie.
        by_name = (
            asyncio.create_task(
                named_like(request.message, profile, request, hidden, locale, family)
            )
            if profile and may_be_a_name(request.message)
            else None
        )
        try:
            async with asyncio.timeout(CHAT_TURN_SECONDS):
                async for event in runner.run_async(
                    user_id=user.uid,
                    session_id=session.id,
                    new_message=types.Content(
                        role="user", parts=[types.Part(text=request.message)]
                    ),
                    state_delta={
                        "family": describe_family(profile, request.watching),
                        "today": date.today().isoformat(),
                        "filters": describe_filters(request.filters),
                        PAGE_FILTERS_STATE_KEY: page_filters(request.filters),
                        # The page's language, so the answer follows the language the family picked.
                        "language": LANGUAGE_NAMES[locale],
                        LOCALE_STATE_KEY: locale,
                        HIDDEN_STATE_KEY: hidden,
                        SEEN_STATE_KEY: [m.title.key for m in marks if m.seen],
                        GUARD_STATE_KEY: family_guard(profile, request.watching),
                    },
                ):
                    recorder.event(event)
                    for output in _find_titles_outputs(event):
                        results = output
                        for field in ("results", "near_misses"):
                            known.update({_key(item): item for item in output.get(field) or []})
                    if text := _final_text(event):
                        reply.append(text)
        except LlmBudgetExceededError:
            outcome = "budget"
            note = message("stopped_budget", locale)
        except TimeoutError:
            # Hosting drops the request at 60 s with a bare error page; answer before that, with
            # whatever the turn found so far.
            log.warning("chat turn ran past %s s", CHAT_TURN_SECONDS)
            outcome = "partial"
            failure = f"ran past {CHAT_TURN_SECONDS:g} s"
            if results is None and not reply:
                outcome = "too_slow"
            else:
                note = message("stopped", locale)
        except Exception as exc:  # model quota, network: report, keep the session
            log.warning("chat turn failed: %s", exc)
            outcome, failure = "partial", f"{type(exc).__name__}: {exc}"[:500]
            if results is None and not reply:
                outcome = "busy"
            else:
                note = message("stopped", locale)
        named = None
        if by_name is not None:
            try:
                async with asyncio.timeout(NAME_SEARCH_SECONDS):
                    named = await by_name
            except TimeoutError:
                log.warning("title search ran past %s s", NAME_SEARCH_SECONDS)
        if named and named.get("results") and outcome in {"too_slow", "busy"}:
            # The model failed but the name was found: that answers the question.
            outcome, failure = "partial", failure or outcome
        if outcome not in {"too_slow", "busy"}:
            text = safe_links("\n\n".join(reply).strip(), known)
            answered = chat_cards(text, results, known)
            shown = {_key(r) for r in (answered or {}).get("results") or []}
            # Logged only when it adds a card: most short questions are not a name, and the
            # model's own look-up usually finds the same titles.
            if any(
                _key(n) not in shown
                for field in ("results", "name_misses")
                for n in (named or {}).get(field) or []
            ):
                recorder.tools.append({"name": NAME_SEARCH, "args": {"name": request.message}})
                recorder.tool_output(NAME_SEARCH, named)
            cards = with_marks(with_named_first(answered, named), marks, profile)
            # The page shows cards, never the text: a turn that searched nothing (a question back,
            # a polite no) gets the picks the page's filters find, so there is always something to
            # show. A search that ran and found nothing stays empty: that is its answer.
            if results is None and not _has_cards(cards) and request.filters and profile:
                try:
                    filters = request.filters.model_copy(update={"watching": request.watching})
                    folded = (cards or {}).get("name_misses")
                    cards = with_marks(await find(profile, filters, marks, locale), marks, profile)
                    if cards and folded:
                        # The matches by name stay above the filters' picks, folded.
                        cards = {**cards, "name_misses": folded}
                    from_filters = True
                except HTTPException as exc:
                    log.warning("no filter picks for a turn without cards: %s", exc.detail)
            # The theme asked for found nothing, so the cards are the search without it: say so.
            unmatched = (results or {}).get("themes_without_matches")
            if unmatched and note is None and _has_cards(cards):
                note = message("no_theme", locale)
            if outcome == "ok" and not text and not cards:
                outcome = "no_answer"
        await note_estimates(family, estimated_from_cards(cards))
        await log_turn(
            recorder.record(
                log_id=log_id,
                family_id=family,
                session_id=session.id,
                previous=previous["id"] if previous else None,
                question=request.message,
                locale=locale,
                viewers=log_viewers(profile, request.watching),
                reply=text,
                cards=cards,
                note=note,
                outcome=outcome,
                error=failure,
            ),
            previous,
        )
        if outcome == "too_slow":
            raise HTTPException(504, message("too_slow", locale))
        if outcome == "busy":
            raise HTTPException(503, message("busy", locale))
        if outcome == "no_answer":
            # The model can finish a turn with nothing to show; an empty answer reads as a hang.
            raise HTTPException(502, message("no_answer", locale))
        return {
            "session_id": session.id,
            "log_id": log_id,
            "reply": text,
            "results": localize_output(cards, locale),
            # True when the cards are the page filters' picks, not what the question found.
            "from_filters": from_filters,
            "note": note,
            "quota": quota,
        }

    async def log_turn(record: dict[str, Any], previous: dict[str, Any] | None) -> None:
        """Keeps the question for the Quality page; a store problem never fails the answer."""
        family = record["family"]
        recent_asks[family] = {"id": record["id"], "at": record["at"], "keys": card_keys(record)}
        recent_asks.move_to_end(family)
        while len(recent_asks) > MAX_REMEMBERED_SESSIONS:
            recent_asks.popitem(last=False)
        try:
            await store.put_ask_log(record)
            if previous:
                await store.update_ask_log(
                    previous["id"], {}, {"kind": "asked_again", "at": record["at"]}
                )
        except Exception as exc:
            log.warning("could not keep the ask log: %s", exc)

    async def follow_up(family: str, key: str, kinds: list[str]) -> None:
        """A save or a mark on a card of the family's last answer counts as its reaction."""
        last = recent_asks.get(family_tag(family))
        now = datetime.now(UTC)
        if not kinds or not last or key not in last["keys"] or now - last["at"] > FOLLOW_UP_WINDOW:
            return
        try:
            for kind in kinds:
                await store.update_ask_log(last["id"], {}, {"kind": kind, "key": key, "at": now})
        except Exception as exc:
            log.warning("could not note the follow-up: %s", exc)

    def can_review(user: User) -> bool:
        # Nido's owners (NIDO_ALLOWED_EMAILS); anyone on a local run without sign-in.
        if authenticator.mode == "none":
            return True
        return bool(user.email and user.email.lower() in settings.allowed_emails)

    @app.post("/api/chat/feedback")
    async def chat_feedback(feedback: ChatFeedback, family: Family) -> dict[str, Any]:
        record = await store.get_ask_log(feedback.log_id)
        if record is None or record.get("family") != family_tag(family):
            raise HTTPException(404, "no such answer")
        comment = " ".join((feedback.comment or "").split())[:MAX_COMMENT_CHARS] or None
        await store.update_ask_log(
            feedback.log_id,
            {"rating": feedback.rating, "comment": comment if feedback.rating else None},
        )
        return {"rating": feedback.rating, "comment": comment if feedback.rating else None}

    @app.get("/api/me")
    async def me(user: CurrentUser) -> dict[str, Any]:
        return {"can_review": can_review(user)}

    @app.get("/api/quality")
    async def quality(
        user: CurrentUser,
        family: Family,
        days: Annotated[int, Query(ge=1, le=30)] = 7,
    ) -> dict[str, Any]:
        if not can_review(user):
            raise HTTPException(403, "only Nido's owners see the quality log")
        since = datetime.now(UTC) - timedelta(days=days)
        records = await store.list_ask_logs(since, MAX_QUALITY_ITEMS)
        return {
            "days": days,
            "summary": summarize(records, settings.fallback_model),
            "items": [present_log(r, family) for r in records],
        }

    async def settle_lists(family: str) -> tuple[list[WatchlistItem], list[TitleMark]]:
        """A title sits in one list only: to watch (saved) until it is seen, then on repeat if
        the kids ask for it again; Seen alone is a mark, not a list. Data
        from before that rule is settled here on read: the watchlist's old "watched" flag becomes
        the Seen mark, and a title the family has seen or hidden leaves the to-watch list."""
        items = await store.list_watchlist(family)
        marks = {m.title.key: m for m in await store.list_marks(family)}
        profile = await store.get_profile(family)
        youngest = profile.youngest if profile else 0
        to_watch = []
        for item in items:
            mark = marks.get(item.title.key)
            if item.watched and not (mark and mark.seen):
                mark = (
                    mark
                    or TitleMark(
                        title=item.title,
                        name=item.name,
                        year=item.year,
                        poster_url=item.poster_url,
                        updated_at=item.added_at,
                    )
                ).model_copy(update={"seen": True, "seen_at": item.added_at})
                await store.put_mark(family, mark)
                marks[item.title.key] = mark
            if mark and (mark.seen or (mark.ban and mark.ban.active(youngest))):
                await store.delete_watchlist_item(family, item.title.key)
            else:
                to_watch.append(item)
        return to_watch, list(marks.values())

    @app.get("/api/watchlist")
    async def list_watchlist(family: Family) -> dict[str, Any]:
        items, _ = await settle_lists(family)
        return {"items": [i.model_dump(mode="json") for i in items]}

    @app.put("/api/watchlist/{media_type}/{tmdb_id}")
    async def put_watchlist(
        media_type: MediaType,
        tmdb_id: int,
        update: WatchlistUpdate,
        family: Family,
        locale: PageLocale,
    ) -> dict[str, Any]:
        ref = TitleRef(media_type=media_type, tmdb_id=tmdb_id)
        saved = await store.list_watchlist(family)
        existing = {i.title.key: i for i in saved}.get(ref.key)
        if existing is None and len(saved) >= MAX_SAVED_TITLES:
            raise HTTPException(409, message("list_full", locale, limit=MAX_SAVED_TITLES))
        item = WatchlistItem(
            title=ref,
            name=update.name,
            year=update.year,
            poster_url=update.poster_url,
            added_at=existing.added_at if existing else datetime.now(UTC),
        )
        await store.put_watchlist_item(family, item)
        # To watch means not seen yet and not hidden: saving a seen title takes its Seen and On
        # repeat back, and saving a hidden title lets Nido suggest it again.
        mark = await store.get_mark(family, ref.key)
        if mark and (mark.seen or mark.ban):
            mark = mark.model_copy(
                update={
                    "seen": False,
                    "seen_at": None,
                    "rewatch": False,
                    "rewatch_at": None,
                    "ban": None,
                    "updated_at": datetime.now(UTC),
                }
            )
            if mark.empty:
                await store.delete_mark(family, ref.key)
            else:
                await store.put_mark(family, mark)
        await follow_up(family, ref.key, ["saved"] if existing is None else [])
        return {"item": item.model_dump(mode="json")}

    @app.delete("/api/watchlist/{media_type}/{tmdb_id}")
    async def delete_watchlist(media_type: MediaType, tmdb_id: int, family: Family) -> dict:
        await store.delete_watchlist_item(
            family, TitleRef(media_type=media_type, tmdb_id=tmdb_id).key
        )
        return {"ok": True}

    @app.get("/api/titles")
    async def list_marks(family: Family) -> dict[str, Any]:
        profile = await store.get_profile(family)
        _, marks = await settle_lists(family)
        return {"items": [present_mark(m, profile) for m in marks]}

    @app.get("/api/titles/{media_type}/{tmdb_id}", dependencies=[Depends(steady_pace)])
    async def title_details(
        media_type: MediaType,
        tmdb_id: int,
        family: Family,
        locale: PageLocale,
        via: Annotated[str | None, Query(pattern=r"^(movie|tv):\d{1,10}$")] = None,
    ) -> dict[str, Any]:
        # Opening a title the family saved is not a search: TMDB and OMDb answers are cached,
        # so it does not count against the daily quota. Only saved or marked titles open, and
        # the posters of a Collection or Similar list (`via` names the card the list belongs
        # to, and the list itself was counted when it loaded), so the route cannot be used to
        # look up any title without spending anything.
        profile = await require_profile(family)
        marks = await store.list_marks(family)
        key = TitleRef(media_type=media_type, tmdb_id=tmdb_id).key
        known = (
            {m.title.key for m in marks}
            | {i.title.key for i in await store.list_watchlist(family)}
            | {i.title.key for i in await store.list_estimated(family)}
        )
        if key not in known:
            via_type, _, via_id = (via or "").partition(":")
            if not via or not await toolbox.is_related(via_type, int(via_id), key):
                raise HTTPException(404, "only saved, marked or related titles open here")
        await take_quota(family, "details", locale)
        try:
            result = await toolbox.details(media_type.value, tmdb_id, profile, locale)
        except RuntimeError as exc:  # missing TMDB token
            raise HTTPException(503, str(exc)) from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise HTTPException(404, "title not found") from exc
            log.warning("title details failed: %s", exc)
            raise HTTPException(502, message("source_down", locale)) from exc
        except httpx.HTTPError as exc:
            log.warning("title details failed: %s", exc)
            raise HTTPException(502, message("source_down", locale)) from exc
        output = localize_output(with_marks({"results": [result]}, marks, profile), locale) or {}
        return {"result": output["results"][0]}

    @app.get("/api/titles/{media_type}/{tmdb_id}/languages", dependencies=[Depends(steady_pace)])
    async def title_languages(
        media_type: MediaType, tmdb_id: int, family: Family
    ) -> dict[str, Any]:
        """Audio and subtitle languages per service in the family's regions, for Details."""
        if not languages.enabled:
            return {"enabled": False, "regions": []}
        profile = await require_profile(family)
        owner = await store.get_member(family)
        unlimited = bool(owner and owner.email and owner.email.lower() in settings.allowed_emails)

        async def spend() -> bool:
            limit = None if unlimited else settings.max_family_language_lookups_per_day
            today = datetime.now(UTC).date()
            return await store.take_quota(family, "languages", today, limit) is not None

        return await languages.lookup(media_type.value, tmdb_id, profile.regions, spend)

    @app.get(
        "/api/titles/{media_type}/{tmdb_id}/related/{kind}", dependencies=[Depends(steady_pace)]
    )
    async def related_titles(
        media_type: MediaType,
        tmdb_id: int,
        kind: Literal["collection", "similar"],
        family: Family,
        locale: PageLocale,
        age: Annotated[int | None, Query(ge=0, le=MAX_CHILD_AGE + 1)] = None,
    ) -> dict[str, Any]:
        """The posters under a card's Collection or Similar button, loaded when it is pressed."""
        whole_family = profile = await require_profile(family)
        if age is not None:
            # Whoever is watching now, as the Find page chose: only a real child's age counts, so
            # the page can never ask for more than the family's own profile allows.
            if age not in profile.children_ages:
                raise HTTPException(422, "age must be one of the family's children")
            profile = profile.model_copy(update={"children_ages": [age]})
        await take_quota(family, "related", locale)
        marks = await store.list_marks(family)
        try:
            return await toolbox.related(
                kind,
                media_type.value,
                tmdb_id,
                profile,
                # Bans count from the family's youngest, whoever watches tonight.
                hidden=hidden_keys(marks, whole_family),
                locale=locale,
            )
        except RuntimeError as exc:  # missing TMDB token
            raise HTTPException(503, str(exc)) from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise HTTPException(404, "title not found") from exc
            log.warning("related titles failed: %s", exc)
            raise HTTPException(502, message("source_down", locale)) from exc
        except httpx.HTTPError as exc:
            log.warning("related titles failed: %s", exc)
            raise HTTPException(502, message("source_down", locale)) from exc

    @app.post("/api/age-estimates", dependencies=[Depends(steady_pace)])
    async def estimate_ages(
        request: AgeEstimateRequest, family: Family, locale: PageLocale
    ) -> dict[str, Any]:
        """The cards of a search's unrated titles that fit once Nido estimated their age with
        AI. The page asks right after the cards show, so the search never waits for the model.
        Estimates already made cost nothing; new ones count against the family's daily share."""
        profile = await require_profile(family)
        ages = watching_ages(profile, request.watching)
        if not getattr(toolbox, "estimating", False):
            return {"results": []}
        marks = await store.list_marks(family)
        try:
            output, estimated = await toolbox.estimate_ages(
                request.items,
                profile.model_copy(update={"children_ages": ages}),
                await estimate_spend(family),
                hidden=hidden_keys(marks, profile),
                locale=locale,
            )
        except RuntimeError as exc:  # missing TMDB token
            raise HTTPException(503, str(exc)) from exc
        except httpx.HTTPError as exc:
            log.warning("age estimates failed: %s", exc)
            raise HTTPException(502, message("source_down", locale)) from exc
        now = datetime.now(UTC)
        await note_estimates(
            family,
            [
                EstimatedTitle(
                    title=TitleRef(media_type=c.title.media_type, tmdb_id=c.title.tmdb_id),
                    name=c.title.text(locale)[0],
                    year=c.title.year,
                    poster_url=c.title.poster_url,
                    age=c.estimate.age,
                    categories=c.estimate.categories,
                    estimated_at=c.estimate.estimated_at,
                    noted_at=now,
                )
                for c in estimated
                if c.estimate is not None
            ],
        )
        found = with_marks(output, marks, profile) or {}
        return {"results": (localize_output(found, locale) or {}).get("results") or []}

    @app.get("/api/age-estimates")
    async def list_estimates(family: Family) -> dict[str, Any]:
        """The titles Nido gave an AI age estimate in this family's searches, newest first."""
        items = await store.list_estimated(family)
        return {"items": [i.model_dump(mode="json") for i in items]}

    @app.delete("/api/age-estimates/{media_type}/{tmdb_id}")
    async def delete_estimate(media_type: MediaType, tmdb_id: int, family: Family) -> dict:
        """Deletes the estimate, for every family, so the next search makes it again."""
        title_ref = TitleRef(media_type=media_type, tmdb_id=tmdb_id)
        if title_ref.key not in {i.title.key for i in await store.list_estimated(family)}:
            raise HTTPException(404, "not in the family's AI estimates")
        ages = getattr(toolbox, "ages", None)
        if ages is not None:
            await ages.forget(title_ref)
        await store.delete_estimated(family, title_ref.key)
        return {"deleted": title_ref.key}

    @app.put("/api/titles/{media_type}/{tmdb_id}")
    async def put_mark(
        media_type: MediaType,
        tmdb_id: int,
        update: MarkUpdate,
        family: Family,
        locale: PageLocale,
    ) -> dict[str, Any]:
        profile = await store.get_profile(family)
        ref = TitleRef(media_type=media_type, tmdb_id=tmdb_id)
        now = datetime.now(UTC)
        mark = await store.get_mark(family, ref.key)
        if mark is None:
            if len(await store.list_marks(family)) >= MAX_SAVED_TITLES:
                raise HTTPException(409, message("list_full", locale, limit=MAX_SAVED_TITLES))
            mark = TitleMark(title=ref, name=update.name, updated_at=now)
        changes: dict[str, Any] = {
            "name": update.name,
            "year": update.year if update.year is not None else mark.year,
            "poster_url": update.poster_url or mark.poster_url,
            "updated_at": now,
        }
        for flag in MARK_FLAGS:
            if getattr(update, flag) is not None:
                changes[flag] = getattr(update, flag)
        # On repeat is a kind of seen: turning it on marks the title seen, and taking Seen back
        # takes On repeat with it.
        if changes.get("rewatch"):
            changes["seen"] = True
        elif changes.get("seen") is False:
            changes["rewatch"] = False
        # The day it was seen is kept through later marks, and goes when Seen is taken back.
        if changes.get("seen") and not mark.seen:
            changes["seen_at"] = now
        elif changes.get("seen") is False:
            changes["seen_at"] = None
        # The same for the day it went on repeat.
        if changes.get("rewatch") and not mark.rewatch:
            changes["rewatch_at"] = now
        elif changes.get("rewatch") is False:
            changes["rewatch_at"] = None
        # Liked and disliked are one three-way choice per audience: turning one on clears the other.
        for liked, disliked in OPPOSITE_MARKS:
            if changes.get(liked) and changes.get(disliked):
                raise HTTPException(422, f"{liked} and {disliked} cannot both be true")
            if changes.get(liked):
                changes[disliked] = False
            elif changes.get(disliked):
                changes[liked] = False
        if "ban" in update.model_fields_set:
            request = update.ban
            if request is None:
                changes["ban"] = None
            elif request.scope is BanScope.ALWAYS:
                changes["ban"] = Ban(scope=BanScope.ALWAYS, at=now)
            else:
                if profile is None:
                    raise HTTPException(409, "set up the family profile first")
                until = request.until_age or default_ban_until(
                    profile.youngest, request.baseline_age
                )
                if until <= profile.youngest:
                    raise HTTPException(
                        422,
                        "until_age must be above the youngest child's age (at most 17); "
                        "use scope 'always' instead",
                    )
                changes["ban"] = Ban(scope=BanScope.AGE, until_age=until, at=now)
        mark = mark.model_copy(update=changes)
        await follow_up(
            family,
            ref.key,
            [f for f in MARK_FLAGS if changes.get(f)]
            + (["dont_suggest"] if changes.get("ban") else []),
        )
        if mark.empty:
            await store.delete_mark(family, ref.key)
        else:
            await store.put_mark(family, mark)
        if mark.seen or changes.get("ban"):
            # Seen it, or hidden it until an age or for good: it leaves the to-watch list.
            await store.delete_watchlist_item(family, ref.key)
        return {"item": present_mark(mark, profile)}

    def present_member(m: Member, me: Member) -> dict[str, Any]:
        return {**m.model_dump(mode="json"), "you": m.uid == me.uid}

    @app.get("/api/family")
    async def get_family(member: CurrentMember) -> dict[str, Any]:
        members = await store.list_members(member.family_id)
        return {
            "role": member.role.value,
            "members": [present_member(m, member) for m in members],
        }

    @app.post("/api/family/invites")
    async def create_invite(member: CurrentMember) -> dict[str, Any]:
        if len(await store.list_members(member.family_id)) >= MAX_FAMILY_MEMBERS:
            raise HTTPException(409, f"a family has at most {MAX_FAMILY_MEMBERS} members")
        now = datetime.now(UTC)
        invite = Invite(
            token=secrets.token_urlsafe(18),
            family_id=member.family_id,
            created_by=member.uid,
            created_at=now,
            expires_at=now + INVITE_TTL,
        )
        await store.put_invite(invite)
        return {"token": invite.token, "expires_at": invite.expires_at.isoformat()}

    @app.post("/api/invites/{token}")
    async def accept_invite(token: str, user: CurrentUser, locale: PageLocale) -> dict[str, Any]:
        gone = HTTPException(410, "this invite link has expired or was already used")
        now = datetime.now(UTC)
        invite = await store.get_invite(token)
        if invite is None:
            raise gone
        current = await store.get_member(user.uid)
        if current and current.family_id == invite.family_id:
            return {"family_id": invite.family_id, "joined": False}
        # A used link never works again, not even for whoever used it and was removed since.
        if invite.expires_at <= now or invite.used_by is not None:
            raise gone
        # A link dies with its maker's place in the family: a member the owner removed cannot
        # come back, or let someone else in, with a link made before.
        maker = await store.get_member(invite.created_by)
        if maker is None or maker.family_id != invite.family_id:
            raise gone
        if current and len(await store.list_members(current.family_id)) > 1:
            # Leaving would strand the others' shared data behind someone who no longer sees it.
            raise HTTPException(409, message("leave_first", locale))
        if len(await store.list_members(invite.family_id)) >= MAX_FAMILY_MEMBERS:
            raise HTTPException(409, f"that family already has {MAX_FAMILY_MEMBERS} members")
        if await store.claim_invite(token, user.uid, now) is None:
            raise gone
        await store.put_member(
            Member(uid=user.uid, family_id=invite.family_id, email=user.email, joined_at=now)
        )
        return {"family_id": invite.family_id, "joined": True}

    @app.delete("/api/family/members/{uid}")
    async def remove_member(uid: str, member: CurrentMember) -> dict[str, Any]:
        target = await store.get_member(uid)
        if target is None or target.family_id != member.family_id:
            raise HTTPException(404, "no such member in your family")
        if uid == member.uid:
            if member.role is FamilyRole.OWNER:
                raise HTTPException(409, "the owner cannot leave their own family")
        elif member.role is not FamilyRole.OWNER:
            raise HTTPException(403, "only the family's owner can remove members")
        await store.delete_member(uid)
        return {"ok": True}

    if settings.web_dir and Path(settings.web_dir).is_dir():
        app.mount("/", StaticFiles(directory=settings.web_dir, html=True), name="web")

    return app
