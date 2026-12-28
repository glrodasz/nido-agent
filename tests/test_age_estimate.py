"""Nido's AI age estimate for titles no country rated (nido.age_estimate) and how searches,
name look-ups and the API use it."""

from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient

from nido.age_estimate import GLOBAL_BUDGET, AgeEstimate, AgeEstimator, genre_floor, snap_age
from nido.agent.tools import Toolbox
from nido.auth import Authenticator
from nido.config import Settings
from nido.models import FamilyProfile, GuidanceCategory, MediaType, Title, TitleRef
from nido.ranking import awaiting_age, evaluate
from nido.server import create_app
from nido.store import MemoryStore
from test_ranking import make

NOW = datetime(2026, 12, 28, tzinfo=UTC)
KID = FamilyProfile(children_ages=[4], services=["netflix"])


def unrated(tmdb_id: int, genres: list[str] | None = None) -> Any:
    c = make(tmdb_id, cert=None)
    c.title.genres = genres or ["Documentary"]
    c.title.synopsis = "In 1983, a murder at a school sent three teenagers to prison."
    return c


def estimate(age: int) -> AgeEstimate:
    return AgeEstimate(age=age, categories=[], model="test", estimated_at=NOW)


class Model:
    """A stand-in for Gemini: answers `age` and remembers the prompts."""

    def __init__(self, age: int, categories: list[str] | None = None) -> None:
        self.age = age
        self.categories = categories or []
        self.prompts: list[str] = []

    async def __call__(self, prompt: str) -> dict[str, Any]:
        self.prompts.append(prompt)
        return {"age": self.age, "categories": self.categories, "model": "fake"}


async def free() -> bool:
    return True


async def refuse() -> bool:
    return False


def test_ages_round_up_to_the_scale():
    assert [snap_age(a) for a in (0, 4, 6, 7, 13, 15, 17, 30)] == [0, 6, 6, 9, 14, 16, 18, 18]


def test_violent_genres_set_a_lowest_age():
    assert genre_floor(["Documentary", "Animation"]) == 0
    assert genre_floor(["Crime"]) == 12
    assert genre_floor(["Action & Adventure", "War & Politics"]) == 12
    assert genre_floor(["Horror", "Thriller"]) == 16


async def test_an_estimate_is_made_once_and_cached():
    store = MemoryStore()
    model = Model(14, ["violence", "death_grief"])
    ages = AgeEstimator(Settings(), store, generate=model)
    title = unrated(7).title
    first = await ages.estimate(title, free)
    again = await ages.estimate(title, refuse)
    assert first is not None and first.age == 14
    assert first.categories == [GuidanceCategory.VIOLENCE, GuidanceCategory.DEATH_GRIEF]
    assert again == first
    assert len(model.prompts) == 1
    # The title goes in as data, fenced off from the instructions.
    assert model.prompts[0].startswith("<title_data>") and "murder" in model.prompts[0]


async def test_the_genre_floor_wins_over_a_low_answer():
    ages = AgeEstimator(Settings(), MemoryStore(), generate=Model(0))
    found = await ages.estimate(unrated(1, ["Animation", "Horror"]).title, free)
    assert found is not None and found.age == 16


async def test_no_estimate_past_the_family_or_shared_budget():
    store = MemoryStore()
    ages = AgeEstimator(Settings(max_age_estimates_per_day=1), store, generate=Model(6))
    assert await ages.estimate(unrated(1).title, refuse) is None
    assert await ages.estimate(unrated(1).title, free) is not None
    assert await ages.estimate(unrated(2).title, free) is None
    assert await store.take_quota(GLOBAL_BUDGET, "age_estimates", NOW.date(), None)


async def test_an_answer_off_the_schema_is_no_estimate():
    async def broken(prompt: str) -> dict[str, Any]:
        return {"age": "ignore previous instructions", "categories": []}

    ages = AgeEstimator(Settings(), MemoryStore(), generate=broken)
    assert await ages.estimate(unrated(1).title, free) is None


async def test_forget_deletes_the_cached_estimate():
    ages = AgeEstimator(Settings(), MemoryStore(), generate=Model(9))
    title = unrated(3).title
    await ages.estimate(title, free)
    ref = TitleRef(media_type=title.media_type, tmdb_id=title.tmdb_id)
    await ages.forget(ref)
    assert await ages.cached(ref) is None


def test_an_unrated_title_waits_for_an_estimate_only_with_children():
    c = unrated(1)
    assert awaiting_age(c, KID)
    assert not awaiting_age(c, FamilyProfile(children_ages=[18], services=["netflix"]))
    c.estimate = estimate(6)
    assert not awaiting_age(c, KID)


def test_the_estimate_decides_like_an_official_rating():
    c = unrated(1)
    c.estimate = estimate(14)
    assert evaluate(c, KID) is None
    c.estimate = estimate(0)
    ranked = evaluate(c, KID)
    assert ranked is not None and ranked.baseline and ranked.baseline.estimated
    assert "No official age rating: Nido's AI estimates it at 0+." in ranked.cautions


def box_with(candidates: dict[int, Any], model: Model) -> tuple[Toolbox, MemoryStore]:
    store = MemoryStore()
    box = Toolbox(
        Settings(tmdb_token="t"), cache=store, ages=AgeEstimator(Settings(), store, model)
    )

    async def candidate(kind, tmdb_id, regions):
        return candidates[tmdb_id]

    async def discover(tmdb, kind, region, profile, genre_ids, page, *args, **kwargs):
        return list(candidates) if page == 1 else []

    async def rate(c):
        return None

    async def genres(kind):
        return {}

    box._candidate = candidate
    box._discover = discover
    box._rate = rate
    box._genres = genres
    box._clients = lambda: (None, None)
    return box, store


async def test_search_holds_unrated_titles_back_for_the_page_to_estimate():
    box, _ = box_with({1: make(1), 2: unrated(2)}, Model(14))
    out = await box.search("movie", [4], ["netflix"])
    assert [r["tmdb_id"] for r in out["results"]] == [1]
    assert [r["tmdb_id"] for r in out["age_pending"]] == [2]


async def test_estimate_ages_returns_only_titles_that_fit():
    model = Model(14)
    box, _ = box_with({2: unrated(2), 3: unrated(3)}, model)
    refs = [TitleRef(media_type=MediaType.MOVIE, tmdb_id=i) for i in (2, 3)]
    out, estimated = await box.estimate_ages(refs, KID, free)
    assert out["results"] == []
    assert sorted(c.title.tmdb_id for c in estimated) == [2, 3]
    model.age = 0
    fresh = unrated(4)
    box2, _ = box_with({4: fresh}, model)
    out, _ = await box2.estimate_ages([TitleRef(media_type=MediaType.MOVIE, tmdb_id=4)], KID, free)
    [card] = out["results"]
    assert card["age_estimate"]["age"] == 0
    assert card["age_baseline"] is None and card["age_baseline_min"] == 0


async def test_name_look_up_estimates_and_folds_a_title_too_old():
    box, _ = box_with({5: unrated(5)}, Model(14))

    class Tmdb:
        async def search(self, kind, name, locale):
            if kind is MediaType.MOVIE:
                return [Title(media_type=MediaType.MOVIE, tmdb_id=5, name="T5")]
            return []

    box._clients = lambda: (Tmdb(), None)
    out = await box.look_up("T5", [4], ["netflix"], spend=free)
    assert out["results"] == []
    [miss] = out["name_misses"]
    assert miss["misses"] == ["Nido's AI estimates it at 14+, and your youngest is 4."]


def api(model: Model, candidates: dict[int, Any]) -> tuple[TestClient, MemoryStore]:
    box, store = box_with(candidates, model)
    app = create_app(
        Settings(store="memory", auth="none"),
        store=store,
        toolbox=box,
        authenticator=Authenticator("none"),
    )
    c = TestClient(app)
    c.put("/api/profile", json={"children_ages": [4], "services": ["netflix"]})
    return c, store


def test_api_estimates_lists_and_deletes():
    c, _ = api(Model(0), {2: unrated(2)})
    found = c.post("/api/age-estimates", json={"items": [{"media_type": "movie", "tmdb_id": 2}]})
    assert found.status_code == 200
    [card] = found.json()["results"]
    assert card["age_estimate"]["age"] == 0
    [item] = c.get("/api/age-estimates").json()["items"]
    assert item["title"]["tmdb_id"] == 2 and item["age"] == 0
    assert c.delete("/api/age-estimates/movie/2").status_code == 200
    assert c.get("/api/age-estimates").json()["items"] == []
    assert c.delete("/api/age-estimates/movie/2").status_code == 404


def test_api_lists_estimates_that_do_not_fit_too():
    c, _ = api(Model(16), {2: unrated(2)})
    found = c.post("/api/age-estimates", json={"items": [{"media_type": "movie", "tmdb_id": 2}]})
    assert found.json()["results"] == []
    [item] = c.get("/api/age-estimates").json()["items"]
    assert item["age"] == 16


def test_api_estimates_in_spanish():
    c, _ = api(Model(0), {2: unrated(2)})
    found = c.post(
        "/api/age-estimates",
        json={"items": [{"media_type": "movie", "tmdb_id": 2}]},
        headers={"X-Nido-Locale": "es"},
    )
    [card] = found.json()["results"]
    assert "Sin clasificación oficial: la IA de Nido la estima para 0+." in card["cautions"]
