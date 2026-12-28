"""Data model: identity, availability, classifications, ratings, evidence and AI assessments are
separate records so every claim keeps its provenance and AI summaries can be regenerated when the
evidence under them changes."""

from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, Field, HttpUrl


class MediaType(StrEnum):
    MOVIE = "movie"
    TV = "tv"


class AccessType(StrEnum):
    SUBSCRIPTION = "subscription"
    ADS = "ads"
    RENT = "rent"
    BUY = "buy"
    ADDON = "addon"


class EvidenceType(StrEnum):
    OFFICIAL = "official"
    EDITORIAL = "editorial"
    USER = "user"
    AI_INFERENCE = "ai_inference"


class GuidanceCategory(StrEnum):
    VIOLENCE = "violence"
    FRIGHTENING = "frightening"
    LANGUAGE = "language"
    SEX_NUDITY = "sex_nudity"
    ROMANCE = "romance"
    SUBSTANCES = "substances"
    BULLYING_DISCRIMINATION = "bullying_discrimination"
    DEATH_GRIEF = "death_grief"
    IMITABLE_BEHAVIOR = "imitable_behavior"
    OTHER = "other"


class Frequency(StrEnum):
    BRIEF = "brief"
    RECURRING = "recurring"
    CENTRAL = "central"


class TitleRef(BaseModel):
    media_type: MediaType
    tmdb_id: int
    season: int | None = None

    @property
    def key(self) -> str:
        base = f"{self.media_type}:{self.tmdb_id}"
        return base if self.season is None else f"{base}:s{self.season}"


class TitleText(BaseModel):
    """A title's name and synopsis in one language; blank where TMDB has no translation."""

    name: str = ""
    synopsis: str = ""


# Characters a reader of es/en/pt can read: Latin letters, digits, punctuation and spaces.
_LATIN = re.compile(r"[\u0000-\u024F\u1E00-\u1EFF\u2000-\u206F]*")


class Title(BaseModel):
    media_type: MediaType
    tmdb_id: int
    imdb_id: str | None = None
    name: str
    year: int | None = None
    # Movie release or series first air date; series also carry their latest episode's date.
    release_date: date | None = None
    last_air_date: date | None = None
    runtime_min: int | None = None
    season_count: int | None = None
    genres: list[str] = Field(default_factory=list)
    synopsis: str = ""
    poster_url: HttpUrl | None = None
    # YouTube trailer ids by language (es, en, pt): the card plays the page's language first.
    trailers: dict[str, str] = Field(default_factory=dict)
    # The name in the title's own language ("Le Petit Prince", "となりのトトロ").
    original_name: str | None = None
    # Name and synopsis by app language (es, pt); `name` and `synopsis` are the English ones.
    translations: dict[str, TitleText] = Field(default_factory=dict)
    # The TMDB collection a movie belongs to (a film and its sequels), when it has one.
    collection_id: int | None = None

    def text(self, locale: str) -> tuple[str, str, str | None]:
        """Name, synopsis and the original title to show under the name, in `locale`, falling
        back to English field by field. The original title shows only when it differs from the
        name; one in a script the reader may not read (Japanese) gives way to the English name."""
        local = self.translations.get(locale) or TitleText()
        name = local.name or self.name
        original = self.original_name
        if not original or not _LATIN.fullmatch(original):
            original = self.name
        if original.casefold() == name.casefold():
            original = None
        return name, local.synopsis or self.synopsis, original

    @property
    def latest_date(self) -> date | None:
        """How recent the title is: a series still airing is as new as its last episode."""
        return self.last_air_date or self.release_date


class Availability(BaseModel):
    title: TitleRef
    region: str
    service_key: str | None = Field(
        default=None, description="Supported service this offer belongs to, if any."
    )
    provider_name: str
    access: AccessType
    link: HttpUrl | None = None
    source: str
    verified_at: datetime


class Classification(BaseModel):
    title: TitleRef
    region: str
    issuer: str
    value: str
    min_age: int | None = None
    descriptors: list[str] = Field(default_factory=list)
    version: str | None = Field(default=None, description="Cut or release, e.g. 'theatrical'.")
    source: str
    source_url: HttpUrl | None = None
    retrieved_at: datetime


class Rating(BaseModel):
    title: TitleRef
    source: str
    score: float
    scale: float = 10.0
    votes: int | None = None
    source_url: HttpUrl | None = None
    retrieved_at: datetime


class GuidanceObservation(BaseModel):
    """One sourced claim about a title's content. Append-only; never edited by the AI layer."""

    title: TitleRef
    source: str
    source_url: HttpUrl
    evidence: EvidenceType
    category: GuidanceCategory
    observation: str = Field(description="Own short paraphrase, never copied review text.")
    intensity: str | None = Field(default=None, description="Only when the source states it.")
    frequency: Frequency | None = None
    spoiler: bool = False
    region: str | None = None
    published_at: datetime | None = None
    retrieved_at: datetime
    confidence: float = Field(ge=0, le=1)


class CategoryAssessment(BaseModel):
    category: GuidanceCategory
    summary: str
    observation_ids: list[str] = Field(
        min_length=1, description="Every statement must cite at least one observation."
    )
    disagreement: str | None = None
    uncertainty: str | None = None


class Assessment(BaseModel):
    """AI synthesis for one title and one family profile version. Regenerable from evidence."""

    title: TitleRef
    profile_version: str
    categories: list[CategoryAssessment]
    why_recommended: str
    model: str
    generated_at: datetime


# From this age on a person counts as an adult: no age rating limits them.
ADULT_AGE = 18


class FamilyProfile(BaseModel):
    """Minimal personal data: ages, never birthdates. A child may have an optional nickname so the
    family can pick who is watching; nicknames stay in the app and never reach the model."""

    # An age of ADULT_AGE means "18 or older": an adult child, with no age limits of its own.
    children_ages: list[int] = Field(min_length=1)
    # Aligned with children_ages; "" for a child without a nickname.
    children_names: list[str] = Field(default_factory=list)
    # Catalog regions whose streaming offers count (a VPN can add more than the home one).
    # Age ratings do not depend on them: they come from every reference country.
    regions: list[str] = Field(default_factory=lambda: ["SE"], min_length=1)
    services: list[str] = Field(default_factory=list)
    preferred_genres: list[str] = Field(default_factory=list)
    avoid_categories: list[GuidanceCategory] = Field(default_factory=list)
    max_runtime_min: int | None = None
    # Shortest acceptable runtime: set by Find's length range, never by the profile form.
    min_runtime_min: int | None = None
    mood: str | None = None
    min_imdb_rating: float | None = None
    # Languages the family prefers, most wanted first (two-letter codes such as "es"): a card's
    # Details highlights them among each service's audio and subtitles. Never sent to the model.
    audio_languages: list[str] = Field(default_factory=list)
    subtitle_languages: list[str] = Field(default_factory=list)

    @property
    def youngest(self) -> int:
        return min(self.children_ages)

    def watching(self, children: list[int] | None) -> list[int]:
        """The ages of the children watching this time, by position in children_ages; none
        picked means the whole family. Raises IndexError for a position the profile lacks."""
        if not children:
            return list(self.children_ages)
        if any(i < 0 for i in children):
            raise IndexError("child positions start at 0")
        return [self.children_ages[i] for i in dict.fromkeys(children)]


class Feedback(BaseModel):
    title: TitleRef
    saved: bool = False
    watched: bool = False
    rejected: bool = False
    stars: int | None = Field(default=None, ge=1, le=5)
    at: datetime


class BanScope(StrEnum):
    AGE = "age"  # for the youngest child's current age range; lifts at `until_age`
    ALWAYS = "always"


class Ban(BaseModel):
    scope: BanScope
    until_age: int | None = Field(
        default=None,
        ge=1,
        le=17,
        description="Only for scope 'age': lifts once the youngest is this old.",
    )
    at: datetime

    def active(self, youngest: int) -> bool:
        if self.scope is BanScope.ALWAYS:
            return True
        return self.until_age is None or youngest < self.until_age


class TitleMark(BaseModel):
    """The family's own marks on one title. Seen, liked and rewatch never hide a title; an
    active ban or a "didn't like it" keeps it out of every search, daily pick and chat shortlist."""

    title: TitleRef
    name: str
    year: int | None = None
    poster_url: HttpUrl | None = None
    seen: bool = False
    # When the family marked it seen, to list what they watched newest first. Missing on marks
    # made before it was recorded: those fall back to `updated_at`.
    seen_at: datetime | None = None
    liked_adults: bool = False
    liked_child: bool = False
    # The opposite verdicts. A title is liked, disliked or neither per audience, never both;
    # marks stored before these existed read as "neither".
    disliked_adults: bool = False
    disliked_child: bool = False
    # The kids ask for it again and again: a good pick to put on even though it's been seen.
    rewatch: bool = False
    # When it went on repeat, to list those newest first. Missing on marks made before it was
    # recorded: those fall back to `seen_at`, then `updated_at`.
    rewatch_at: datetime | None = None
    ban: Ban | None = None
    updated_at: datetime

    @property
    def empty(self) -> bool:
        return not (
            self.seen
            or self.liked_adults
            or self.liked_child
            or self.disliked_adults
            or self.disliked_child
            or self.rewatch
            or self.ban
        )


class WatchlistItem(BaseModel):
    """A title the family saved, with enough to show it without another API call."""

    title: TitleRef
    name: str
    year: int | None = None
    poster_url: HttpUrl | None = None
    # Only on items stored before Seen became the one "watched" flag; the server turns it into
    # the Seen mark the next time the family's lists load.
    watched: bool = False
    added_at: datetime


class EstimatedTitle(BaseModel):
    """A title with no official age rating that Nido gave an AI age estimate while searching for
    the family: its list in the Watchlist tab, so the family can check or delete each estimate.
    The estimate itself is shared by every family (nido.age_estimate); this is the family's note
    of it, with enough to show the row without another API call."""

    title: TitleRef
    name: str
    year: int | None = None
    poster_url: HttpUrl | None = None
    age: int
    categories: list[GuidanceCategory] = Field(default_factory=list)
    estimated_at: datetime
    noted_at: datetime


class FamilyRole(StrEnum):
    OWNER = "owner"
    MEMBER = "member"


class Member(BaseModel):
    """One account's place in a family. Every member sees and edits the same profile, watchlist
    and marks. A family's id is its owner's uid, so a family started before sharing existed keeps
    its data."""

    uid: str
    family_id: str
    email: str | None = None
    role: FamilyRole = FamilyRole.MEMBER
    joined_at: datetime


class Invite(BaseModel):
    """A single-use link that lets any Google account join a family."""

    token: str
    family_id: str
    created_by: str
    created_at: datetime
    expires_at: datetime
    used_by: str | None = None
