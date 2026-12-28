import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nido import server
from nido.agent.budget import LlmBudgetExceededError
from nido.auth import LOCAL_UID, Authenticator, User
from nido.config import Settings
from nido.models import FamilyProfile, GuidanceCategory, MediaType
from nido.server import chat_cards, create_app, describe_family, titles_named
from nido.store import MemoryStore

PROFILE = {
    "children_ages": [9, 6],
    "regions": ["se", "no"],
    "services": ["netflix", "disney_plus", "not_a_service"],
    "avoid_categories": ["frightening"],
    "max_runtime_min": 110,
    "preferred_genres": ["Comedy"],
}
RESULT = {
    "regions": ["SE"],
    "results": [{"title": "Paddington 2", "media_type": "movie", "tmdb_id": 1}],
}


class FakeToolbox:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        # Titles look_up finds by name: question -> cards.
        self.named: dict[str, list[dict[str, Any]]] = {}
        # Matches by name that do not fit: question -> cards with their misses.
        self.name_misses: dict[str, list[dict[str, Any]]] = {}

    async def search(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return RESULT

    async def find_titles(self, **kwargs: Any) -> dict[str, Any]:
        return await self.search(**kwargs)

    async def look_up_title(self, **kwargs: Any) -> dict[str, Any]:
        return RESULT

    async def look_up(self, name: str, ages: list[int], services: list[str], **kwargs: Any):
        self.calls.append({"look_up": name, "children_ages": ages, **kwargs})
        return {
            "regions": ["SE"],
            "results": self.named.get(name, []),
            "near_misses": [],
            "name_misses": self.name_misses.get(name, []),
        }

    def guidance_links(self, title: str) -> dict[str, Any]:
        return {}

    async def details(
        self, media_type: str, tmdb_id: int, profile: Any, locale: str = "en"
    ) -> dict[str, Any]:
        self.calls.append({"details": (media_type, tmdb_id), "regions": profile.regions})
        return {"title": "Paddington 2", "media_type": media_type, "tmdb_id": tmdb_id}

    async def related(
        self,
        kind: str,
        media_type: str,
        tmdb_id: int,
        profile: Any,
        hidden: list[str] | None = None,
        locale: str = "en",
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "related": (kind, media_type, tmdb_id),
                "ages": profile.children_ages,
                "hidden": hidden,
            }
        )
        return {"kind": kind, "name": None, "items": [{"media_type": "movie", "tmdb_id": 5}]}

    async def is_related(self, media_type: str, tmdb_id: int, key: str) -> bool:
        return (media_type, tmdb_id, key) == ("movie", 1, "movie:5")


def client(**kwargs: Any) -> tuple[TestClient, FakeToolbox]:
    toolbox = kwargs.pop("toolbox", FakeToolbox())
    app = create_app(
        kwargs.pop("settings", None) or Settings(store="memory", auth="none"),
        store=kwargs.pop("store", None) or MemoryStore(),
        toolbox=toolbox,
        authenticator=Authenticator("none"),
        **kwargs,
    )
    return TestClient(app), toolbox


def test_profile_round_trip_normalizes_regions_and_services():
    c, _ = client()
    assert c.get("/api/profile").json() == {"profile": None}
    saved = c.put("/api/profile", json=PROFILE).json()["profile"]
    assert saved["regions"] == ["SE", "NO"]
    assert saved["services"] == ["netflix", "disney_plus"]
    assert c.get("/api/profile").json()["profile"] == saved


def test_profile_keeps_preferred_languages_in_order():
    c, _ = client()
    body = {**PROFILE, "audio_languages": ["sv", "es", "sv"], "subtitle_languages": ["en", "es"]}
    saved = c.put("/api/profile", json=body).json()["profile"]
    assert saved["audio_languages"] == ["sv", "es"]
    assert saved["subtitle_languages"] == ["en", "es"]


@pytest.mark.parametrize(
    "patch",
    [
        {"regions": ["Sweden"]},
        {"children_ages": [19]},
        {"children_ages": [-1]},
        {"children_ages": []},
        {"children_ages": list(range(11))},
        {"audio_languages": ["es", "sv", "en", "fr", "de"]},
        {"subtitle_languages": ["Spanish"]},
    ],
)
def test_profile_rejects_bad_values(patch):
    c, _ = client()
    assert c.put("/api/profile", json={**PROFILE, **patch}).status_code == 422


def test_search_needs_a_profile_then_uses_it():
    c, toolbox = client()
    assert c.post("/api/search", json={"media_type": "movie"}).status_code == 409
    c.put("/api/profile", json=PROFILE)
    response = c.post("/api/search", json={"media_type": "tv", "max_runtime_min": 30})
    assert response.json()["results"] == [{**RESULT["results"][0], "mark": None}]
    call = toolbox.calls[-1]
    assert call["media_type"] == "tv"
    assert call["children_ages"] == [9, 6]
    assert call["regions"] == ["SE", "NO"]
    assert call["max_runtime_min"] == 30  # request overrides the profile
    assert call["avoid"] == ["frightening"]  # profile fills what the request leaves out
    assert call["genres"] == [] and call["prefer_genres"] == ["Comedy"]  # favourites only boost
    assert call["exclude_genres"] == []
    c.post("/api/search", json={"genres": ["Animation"], "exclude_genres": ["Comedy"]})
    assert toolbox.calls[-1]["exclude_genres"] == ["Comedy"]
    assert toolbox.calls[-1]["match_all_genres"] is False
    c.post("/api/search", json={"genres": ["Comedy", "Romance"], "match_all_genres": True})
    assert toolbox.calls[-1]["match_all_genres"] is True


def test_search_can_clear_profile_avoidances():
    c, toolbox = client()
    c.put("/api/profile", json=PROFILE)
    c.post("/api/search", json={"avoid": []})
    assert toolbox.calls[-1]["avoid"] == []


def test_search_can_lift_the_profile_limits():
    # The profile's length and score are Find's defaults: an explicit null means "any".
    c, toolbox = client()
    c.put("/api/profile", json={**PROFILE, "max_runtime_min": 60, "min_imdb_rating": 7})
    c.post("/api/search", json={})
    assert toolbox.calls[-1]["max_runtime_min"] == 60
    assert toolbox.calls[-1]["min_imdb_rating"] == 7
    c.post("/api/search", json={"max_runtime_min": None, "min_imdb_rating": None})
    assert toolbox.calls[-1]["max_runtime_min"] is None
    assert toolbox.calls[-1]["min_imdb_rating"] is None


def test_search_passes_the_length_range():
    # The lower end of Find's length range has no profile default.
    c, toolbox = client()
    c.put("/api/profile", json=PROFILE)
    c.post("/api/search", json={})
    assert toolbox.calls[-1]["min_runtime_min"] is None
    c.post("/api/search", json={"min_runtime_min": 30, "max_runtime_min": 120})
    assert (toolbox.calls[-1]["min_runtime_min"], toolbox.calls[-1]["max_runtime_min"]) == (30, 120)


def test_search_passes_the_release_filter():
    c, toolbox = client()
    c.put("/api/profile", json=PROFILE)
    c.post("/api/search", json={"released_since": 2021})
    assert toolbox.calls[-1]["released_since"] == 2021
    c.post("/api/search", json={})
    assert toolbox.calls[-1]["released_since"] is None


def test_watchlist_upsert_keeps_added_at_and_deletes():
    c, _ = client()
    first = c.put("/api/watchlist/movie/1", json={"name": "Paddington 2", "year": 2017}).json()
    again = c.put("/api/watchlist/movie/1", json={"name": "Paddington 2"}).json()
    assert again["item"]["added_at"] == first["item"]["added_at"]
    items = c.get("/api/watchlist").json()["items"]
    assert [i["name"] for i in items] == ["Paddington 2"]
    c.delete("/api/watchlist/movie/1")
    assert c.get("/api/watchlist").json()["items"] == []


def test_chat_is_off_without_a_runner():
    c, _ = client(runner=None)
    assert c.get("/api/config").json()["chat_enabled"] is False
    assert c.post("/api/chat", json={"message": "hi"}).status_code == 503


class FakeSessions:
    def __init__(self) -> None:
        self.sessions: dict[tuple[str, str], Any] = {}

    async def get_session(self, *, app_name: str, user_id: str, session_id: str) -> Any:
        return self.sessions.get((user_id, session_id))

    async def create_session(self, *, app_name: str, user_id: str) -> Any:
        session = SimpleNamespace(id=f"s{len(self.sessions) + 1}")
        self.sessions[(user_id, session.id)] = session
        return session


def event(*, tool_output: dict | None = None, text: str | None = None) -> Any:
    responses = [SimpleNamespace(name="find_titles", response=tool_output)] if tool_output else []
    content = SimpleNamespace(parts=[SimpleNamespace(text=text, thought=False)]) if text else None
    return SimpleNamespace(
        get_function_responses=lambda: responses,
        is_final_response=lambda: text is not None,
        content=content,
    )


class FakeRunner:
    def __init__(self, events: list[Any], fail: Exception | None = None) -> None:
        self.session_service = FakeSessions()
        self.events = events
        self.fail = fail
        self.state_deltas: list[dict] = []

    async def run_async(self, *, user_id, session_id, new_message, state_delta):
        self.state_deltas.append(state_delta)
        for e in self.events:
            yield e
        if self.fail:
            raise self.fail


def test_chat_returns_tool_results_and_reply_and_keeps_the_session():
    runner = FakeRunner([event(tool_output=RESULT), event(text="Try Paddington 2.")])
    c, _ = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    body = c.post("/api/chat", json={"message": "something funny"}).json()
    assert body["reply"] == "Try Paddington 2."
    assert body["results"]["results"][0]["title"] == "Paddington 2"
    assert "Children's ages: 6, 9" in runner.state_deltas[0]["family"]
    again = c.post("/api/chat", json={"message": "more", "session_id": body["session_id"]})
    assert again.json()["session_id"] == body["session_id"]


def movie(tmdb_id: int, title: str, **extra: Any) -> dict[str, Any]:
    return {"title": title, "media_type": "movie", "tmdb_id": tmdb_id, **extra}


ANIMATED = {
    "regions": ["SE"],
    "results": [
        movie(10, "Beauty and the Beast"),
        movie(11, "WALL·E"),
        movie(12, "Ratatouille"),
        movie(13, "Toy Story"),
        movie(14, "Toy Story 4"),
    ],
    "attribution": "TMDB",
}


def test_titles_named_follow_the_reply_and_prefer_the_longest_name():
    reply = "**Toy Story 4 (2019)** is newest. Also **Wall-E** and Ratatouille; WALL·E again."
    named = titles_named(reply, ANIMATED["results"])
    assert [n["tmdb_id"] for n in named] == [14, 11, 12]


def test_chat_cards_put_the_named_titles_first_then_the_rest():
    known = {f"movie:{r['tmdb_id']}": r for r in ANIMATED["results"]}
    cards = chat_cards("Try Ratatouille or WALL·E.", ANIMATED, known)
    assert [r["tmdb_id"] for r in cards["results"]] == [12, 11, 10, 13, 14]
    assert chat_cards("Nothing named here.", ANIMATED, known) is ANIMATED
    assert chat_cards("Hello", None, {}) is None


def test_chat_answer_from_an_earlier_search_still_gets_its_cards():
    runner = FakeRunner([event(tool_output=ANIMATED), event(text="Try WALL·E.")])
    c, _ = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    first = c.post("/api/chat", json={"message": "animated movies"}).json()
    assert first["results"]["results"][0]["title"] == "WALL·E"
    # The follow-up is answered from memory, without a tool call: the cards still follow it.
    runner.events = [event(text="The most recent is **Toy Story 4 (2019)**.")]
    again = c.post(
        "/api/chat", json={"message": "recent ones", "session_id": first["session_id"]}
    ).json()
    assert [r["title"] for r in again["results"]["results"]] == ["Toy Story 4"]
    assert again["results"]["results"][0]["mark"] is None
    # Another session does not see these titles.
    other = c.post("/api/chat", json={"message": "recent ones"}).json()
    assert other["results"] is None


def test_chat_never_brings_back_a_title_banned_since_the_earlier_search():
    runner = FakeRunner([event(tool_output=ANIMATED), event(text="Try WALL·E.")])
    c, _ = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    first = c.post("/api/chat", json={"message": "animated movies"}).json()
    put_mark(c, 11, ban={"scope": "always"})
    runner.events = [event(text="**WALL·E** is still a great pick.")]
    again = c.post(
        "/api/chat", json={"message": "and now?", "session_id": first["session_id"]}
    ).json()
    assert again["results"] is None


def test_chat_named_near_miss_stays_a_near_miss():
    out = {"regions": ["SE"], "results": [], "near_misses": [movie(20, "Shrek", misses=["age"])]}
    cards = chat_cards("Shrek misses your age rule.", out, {"movie:20": out["near_misses"][0]})
    assert cards["results"] == [] and cards["near_misses"][0]["title"] == "Shrek"


def test_chat_budget_stop_keeps_partial_results():
    runner = FakeRunner([event(tool_output=RESULT)], fail=LlmBudgetExceededError("cap"))
    c, _ = client(runner=runner)
    body = c.post("/api/chat", json={"message": "x"}).json()
    assert body["results"]["results"][0]["title"] == "Paddington 2"
    assert "limit" in body["note"]


def test_chat_model_failure_without_output_is_503():
    c, _ = client(runner=FakeRunner([], fail=RuntimeError("429")))
    assert c.post("/api/chat", json={"message": "x"}).status_code == 503


class SlowRunner(FakeRunner):
    async def run_async(self, *, user_id, session_id, new_message, state_delta):
        for e in self.events:
            yield e
        await asyncio.sleep(5)


def test_chat_too_slow_without_output_is_a_clear_504(monkeypatch):
    monkeypatch.setattr(server, "CHAT_TURN_SECONDS", 0.05)
    c, _ = client(runner=SlowRunner([]))
    over = c.post("/api/chat", json={"message": "x"}, headers={"X-Nido-Locale": "es"})
    assert over.status_code == 504 and "tardó demasiado" in over.json()["detail"]


def test_chat_too_slow_keeps_what_it_found(monkeypatch):
    monkeypatch.setattr(server, "CHAT_TURN_SECONDS", 0.05)
    c, _ = client(runner=SlowRunner([event(tool_output=RESULT)]))
    body = c.post("/api/chat", json={"message": "x"}).json()
    assert body["results"]["results"][0]["title"] == "Paddington 2"
    assert body["note"] == "The assistant stopped before finishing."


def test_search_quota_is_per_family_per_day():
    settings = replace(Settings(store="memory", auth="none"), max_searches_per_day=2)
    c, toolbox = client(settings=settings)
    c.put("/api/profile", json=PROFILE)
    first = c.post("/api/search", json={"media_type": "movie"}).json()["quota"]
    assert first == {"used": 1, "limit": 2}
    assert c.post("/api/search", json={"media_type": "movie"}).json()["quota"]["used"] == 2
    over = c.post("/api/search", json={"media_type": "movie"})
    assert over.status_code == 429 and "2 searches" in over.json()["detail"]
    assert len(toolbox.calls) == 2


def test_chat_quota_is_separate_from_search():
    settings = replace(Settings(store="memory", auth="none"), max_chat_turns_per_day=1)
    c, _ = client(settings=settings, runner=FakeRunner([event(text="Hi")]))
    c.put("/api/profile", json=PROFILE)
    assert c.post("/api/chat", json={"message": "x"}).json()["quota"] == {"used": 1, "limit": 1}
    assert c.post("/api/chat", json={"message": "x"}).status_code == 429
    assert c.post("/api/search", json={"media_type": "movie"}).status_code == 200


def test_quota_counts_by_family_and_day():
    store = MemoryStore()
    today, tomorrow = datetime(2026, 1, 1).date(), datetime(2026, 1, 2).date()

    async def take(family: str, day: Any) -> int | None:
        return await store.take_quota(family, "chat", day, 1)

    assert asyncio.run(take("f1", today)) == 1
    assert asyncio.run(take("f1", today)) is None
    assert asyncio.run(take("f2", today)) == 1
    assert asyncio.run(take("f1", tomorrow)) == 1


def test_owner_on_allowlist_has_no_limit_but_sees_usage():
    store = MemoryStore()
    settings = replace(
        Settings(store="memory", auth="none"), max_searches_per_day=1, allowed_emails=("me@x.se",)
    )
    c, _ = client(settings=settings, store=store)
    c.put("/api/profile", json=PROFILE)  # creates the local owner
    owner = asyncio.run(store.get_member(LOCAL_UID))
    asyncio.run(store.put_member(owner.model_copy(update={"email": "me@x.se"})))
    for used in (1, 2, 3):
        quota = c.post("/api/search", json={"media_type": "movie"}).json()["quota"]
        assert quota == {"used": used, "limit": None}


def test_family_description_has_no_identifying_fields():
    text = describe_family(
        FamilyProfile(
            children_ages=[6],
            services=["netflix"],
            avoid_categories=[GuidanceCategory.FRIGHTENING],
        )
    )
    assert "Netflix" in text and "frightening" in text and "SE" in text
    assert describe_family(None) == ""


def test_profile_keeps_optional_nicknames_aligned_with_the_ages():
    c, _ = client()
    saved = c.put(
        "/api/profile", json={**PROFILE, "children_names": ["  Leo  ", "", "extra"]}
    ).json()["profile"]
    assert saved["children_ages"] == [9, 6]
    assert saved["children_names"] == ["Leo", ""]
    no_names = c.put("/api/profile", json={**PROFILE, "children_names": ["", " "]}).json()
    assert no_names["profile"]["children_names"] == []


def test_an_adult_child_is_allowed_and_described_as_adult():
    c, _ = client()
    saved = c.put("/api/profile", json={**PROFILE, "children_ages": [18, 4]}).json()["profile"]
    assert saved["children_ages"] == [18, 4]
    text = describe_family(FamilyProfile(children_ages=[18, 4], children_names=["Ana", "Leo"]))
    assert "Children's ages: 4, 18+ (adult)" in text


def test_search_for_one_child_uses_only_that_childs_age():
    c, toolbox = client()
    c.put("/api/profile", json=PROFILE)
    c.post("/api/search", json={"watching": [0]})
    assert toolbox.calls[-1]["children_ages"] == [9]
    c.post("/api/search", json={"watching": []})
    assert toolbox.calls[-1]["children_ages"] == [9, 6]
    before = len(toolbox.calls)
    assert c.post("/api/search", json={"watching": [5]}).status_code == 422
    assert c.post("/api/search", json={"watching": [-1]}).status_code == 422
    assert len(toolbox.calls) == before


def test_bans_follow_the_whole_family_even_when_one_child_watches():
    c, toolbox = client()
    c.put("/api/profile", json=PROFILE)
    put_mark(c, 2, ban={"scope": "age", "until_age": 8})
    c.post("/api/search", json={"watching": [0]})
    assert toolbox.calls[-1]["hidden"] == ["movie:2"]


def test_chat_for_one_child_narrows_the_guard_and_keeps_names_out():
    runner = FakeRunner([event(tool_output=RESULT), event(text="ok")])
    c, _ = client(runner=runner)
    c.put("/api/profile", json={**PROFILE, "children_names": ["Leo", "Mia"]})
    c.post("/api/chat", json={"message": "x", "watching": [1]})
    state = runner.state_deltas[-1]
    assert state["family_guard"]["children_ages"] == [6]
    assert "Watching this time: only the child aged 6" in state["family"]
    assert "Leo" not in state["family"] and "Mia" not in state["family"]
    c.post("/api/chat", json={"message": "x"})
    assert runner.state_deltas[-1]["family_guard"]["children_ages"] == [9, 6]
    assert "Watching this time" not in runner.state_deltas[-1]["family"]
    assert c.post("/api/chat", json={"message": "x", "watching": [2]}).status_code == 422


def test_firebase_mode_without_token_is_401():
    from nido.auth import FirebaseVerifier

    app = create_app(
        Settings(store="memory", auth="firebase"),
        store=MemoryStore(),
        toolbox=FakeToolbox(),
        authenticator=Authenticator("firebase", FirebaseVerifier("p", ("a@b.c",))),
    )
    c = TestClient(app)
    assert c.get("/api/config").status_code == 200  # public: the sign-in page needs it
    assert c.get("/api/profile").status_code == 401


async def test_toolbox_serves_details_from_cache_with_original_retrieval_time():
    from nido.agent.tools import Toolbox

    store = MemoryStore()
    toolbox = Toolbox(Settings(tmdb_token="t", omdb_key=None), cache=store)
    fetched = []

    class Tmdb:
        async def details(self, media_type, tmdb_id):
            fetched.append(tmdb_id)
            return {"id": tmdb_id, "title": "X"}

    toolbox._tmdb = Tmdb()
    data, first = await toolbox._details(MediaType.MOVIE, 7)
    data2, second = await toolbox._details(MediaType.MOVIE, 7)
    assert fetched == [7] and data == data2 and first == second
    hit = await store.cache_get("tmdb:details:v3:movie:7:en-US", timedelta(days=1))
    assert hit is not None
    assert await store.cache_get("tmdb:details:v3:movie:7:en-US", timedelta(0)) is None


def put_mark(c: TestClient, tmdb_id: int = 1, **fields: Any) -> dict[str, Any]:
    response = c.put(f"/api/titles/movie/{tmdb_id}", json={"name": "Paddington 2", **fields})
    assert response.status_code == 200, response.text
    return response.json()["item"]


def test_marks_are_independent_and_partial_updates_keep_the_rest():
    c, _ = client()
    put_mark(c, seen=True, year=2017)
    put_mark(c, liked_child=True)
    item = put_mark(c, liked_adults=False)
    assert (item["seen"], item["liked_adults"], item["liked_child"]) == (True, False, True)
    assert item["year"] == 2017 and item["ban"] is None and item["ban_active"] is False
    assert [i["key"] for i in c.get("/api/titles").json()["items"]] == ["movie:1"]


def test_liked_and_disliked_are_one_three_way_choice_per_audience():
    c, _ = client()
    item = put_mark(c, liked_adults=True, liked_child=True)
    assert (item["disliked_adults"], item["disliked_child"]) == (False, False)
    # Disliking replaces the like for that audience only.
    item = put_mark(c, disliked_child=True)
    assert (item["liked_child"], item["disliked_child"]) == (False, True)
    assert (item["liked_adults"], item["disliked_adults"]) == (True, False)
    # And liking again replaces the dislike.
    item = put_mark(c, liked_child=True)
    assert (item["liked_child"], item["disliked_child"]) == (True, False)
    response = c.put(
        "/api/titles/movie/1",
        json={"name": "Paddington 2", "liked_adults": True, "disliked_adults": True},
    )
    assert response.status_code == 422
    # A dislike alone is a mark worth keeping; clearing it leaves nothing to store.
    put_mark(c, 2, disliked_adults=True)
    put_mark(c, 2, disliked_adults=False)
    assert [i["key"] for i in c.get("/api/titles").json()["items"]] == ["movie:1"]


def test_marks_stored_before_dislikes_existed_still_load():
    from nido.models import TitleMark

    old = {
        "title": {"media_type": "movie", "tmdb_id": 1},
        "name": "Paddington 2",
        "seen": True,
        "liked_adults": True,
        "liked_child": False,
        "rewatch": False,
        "ban": None,
        "updated_at": "2026-10-25T20:00:00Z",
    }
    mark = TitleMark.model_validate(old)
    assert mark.liked_adults and not mark.disliked_adults and not mark.disliked_child


def test_on_repeat_is_its_own_mark_and_never_hides_a_title():
    c, _ = client()
    item = put_mark(c, rewatch=True, seen=True)
    assert (item["rewatch"], item["seen"], item["ban_active"]) == (True, True, False)
    item = put_mark(c, rewatch=False)
    assert (item["rewatch"], item["seen"]) == (False, True)
    put_mark(c, seen=False)
    assert c.get("/api/titles").json()["items"] == []


def test_a_seen_title_leaves_to_watch_and_on_repeat_is_a_kind_of_seen():
    c, _ = client()

    def saved() -> list[int]:
        return [i["title"]["tmdb_id"] for i in c.get("/api/watchlist").json()["items"]]

    c.put("/api/watchlist/movie/1", json={"name": "Paddington 2"})
    assert saved() == [1]
    # Seen it: it leaves the to-watch list.
    assert put_mark(c, seen=True)["seen"] is True
    assert saved() == []
    # On repeat alone marks it seen; taking Seen back takes On repeat with it.
    put_mark(c, seen=False)
    item = put_mark(c, rewatch=True)
    assert (item["rewatch"], item["seen"]) == (True, True)
    put_mark(c, liked_child=True)
    item = put_mark(c, seen=False)
    assert (item["rewatch"], item["seen"], item["liked_child"]) == (False, False, True)
    # Saving a seen title to watch takes Seen and On repeat back, and keeps the other marks.
    put_mark(c, rewatch=True)
    c.put("/api/watchlist/movie/1", json={"name": "Paddington 2"})
    assert saved() == [1]
    [mark] = c.get("/api/titles").json()["items"]
    assert (mark["rewatch"], mark["seen"], mark["liked_child"]) == (False, False, True)


def test_hiding_a_title_takes_it_off_to_watch_and_saving_it_lets_nido_suggest_it():
    c, _ = client()
    c.put("/api/profile", json=PROFILE)

    def saved() -> list[int]:
        return [i["title"]["tmdb_id"] for i in c.get("/api/watchlist").json()["items"]]

    for tmdb_id in (1, 2, 3):
        c.put(f"/api/watchlist/movie/{tmdb_id}", json={"name": f"Title {tmdb_id}"})
    # Hidden until an age or for good: it leaves the to-watch list straight away.
    put_mark(c, 1, ban={"scope": "age", "until_age": 8})
    put_mark(c, 2, ban={"scope": "always"})
    assert saved() == [3]
    # Other marks leave it where it is.
    put_mark(c, 3, liked_adults=True)
    assert saved() == [3]
    # Taking the ban back does not put it back to watch.
    put_mark(c, 2, ban=None)
    assert sorted(saved()) == [3]
    # Saving a hidden title to watch takes the ban back, and keeps the other marks.
    put_mark(c, 1, liked_child=True)
    c.put("/api/watchlist/movie/1", json={"name": "Title 1"})
    assert sorted(saved()) == [1, 3]
    mark = {m["key"]: m for m in c.get("/api/titles").json()["items"]}["movie:1"]
    assert (mark["ban"], mark["liked_child"]) == (None, True)


def test_titles_hidden_while_saved_before_this_rule_leave_to_watch_on_read():
    import asyncio
    from datetime import UTC, datetime

    from nido.models import Ban, TitleMark, TitleRef, WatchlistItem

    store = MemoryStore()
    c, _ = client(store=store)
    c.put("/api/profile", json=PROFILE)
    family = c.get("/api/family").json()["members"][0]["family_id"]
    now = datetime.now(UTC)
    youngest = min(PROFILE["children_ages"])
    bans = {
        1: Ban(scope="always", at=now),
        2: Ban(scope="age", until_age=youngest + 1, at=now),  # still hidden
        3: Ban(scope="age", until_age=youngest, at=now),  # lifted: the child is old enough
    }

    async def seed() -> None:
        for tmdb_id in (1, 2, 3, 4):
            ref = TitleRef(media_type="movie", tmdb_id=tmdb_id)
            await store.put_watchlist_item(
                family, WatchlistItem(title=ref, name=f"Title {tmdb_id}", added_at=now)
            )
            if tmdb_id in bans:
                await store.put_mark(
                    family,
                    TitleMark(
                        title=ref, name=f"Title {tmdb_id}", ban=bans[tmdb_id], updated_at=now
                    ),
                )

    asyncio.run(seed())
    assert sorted(i["title"]["tmdb_id"] for i in c.get("/api/watchlist").json()["items"]) == [3, 4]


def test_lists_stored_before_the_one_list_rule_settle_on_read():
    import asyncio
    from datetime import UTC, datetime

    from nido.models import TitleMark, TitleRef, WatchlistItem

    store = MemoryStore()
    c, _ = client(store=store)
    c.put("/api/profile", json=PROFILE)
    family = c.get("/api/family").json()["members"][0]["family_id"]
    now = datetime.now(UTC)

    def item(tmdb_id: int, watched: bool) -> WatchlistItem:
        ref = TitleRef(media_type="movie", tmdb_id=tmdb_id)
        return WatchlistItem(title=ref, name=f"Title {tmdb_id}", watched=watched, added_at=now)

    async def seed() -> None:
        await store.put_watchlist_item(family, item(1, True))  # watched in the old list flag
        await store.put_watchlist_item(family, item(2, False))  # saved and on repeat
        await store.put_watchlist_item(family, item(3, False))  # still to watch
        await store.put_mark(
            family,
            TitleMark(
                title=item(2, False).title, name="Title 2", seen=True, rewatch=True, updated_at=now
            ),
        )

    asyncio.run(seed())
    marks = {m["key"]: m for m in c.get("/api/titles").json()["items"]}
    assert marks["movie:1"]["seen"] is True and marks["movie:2"]["rewatch"] is True
    assert [i["title"]["tmdb_id"] for i in c.get("/api/watchlist").json()["items"]] == [3]


def test_the_day_a_title_went_on_repeat_is_kept_until_it_comes_off():
    c, _ = client()
    assert put_mark(c, seen=True)["rewatch_at"] is None
    first = put_mark(c, rewatch=True)["rewatch_at"]
    assert first is not None
    # Later marks, On repeat sent again included, keep the day it first went on repeat.
    put_mark(c, liked_child=True)
    assert put_mark(c, rewatch=True)["rewatch_at"] == first
    assert put_mark(c, rewatch=False)["rewatch_at"] is None
    # Taking Seen back takes On repeat with it, and so does saving the title to watch.
    put_mark(c, rewatch=True)
    assert put_mark(c, seen=False, liked_child=True)["rewatch_at"] is None
    put_mark(c, rewatch=True)
    c.put("/api/watchlist/movie/1", json={"name": "Paddington 2"})
    [mark] = c.get("/api/titles").json()["items"]
    assert (mark["rewatch"], mark["rewatch_at"]) == (False, None)


def test_clearing_every_mark_forgets_the_title():
    c, _ = client()
    put_mark(c, seen=True)
    put_mark(c, seen=False)
    assert c.get("/api/titles").json()["items"] == []


def test_age_ban_defaults_to_the_baseline_or_the_next_age_range():
    c, _ = client()
    c.put("/api/profile", json=PROFILE)  # youngest is 6
    assert put_mark(c, 1, ban={"scope": "age"})["ban"]["until_age"] == 7
    assert put_mark(c, 2, ban={"scope": "age", "baseline_age": 11})["ban"]["until_age"] == 11
    assert put_mark(c, 3, ban={"scope": "age", "until_age": 9})["ban"]["until_age"] == 9
    bad = c.put("/api/titles/movie/4", json={"name": "X", "ban": {"scope": "age", "until_age": 6}})
    assert bad.status_code == 422
    assert put_mark(c, 6, ban={"scope": "age", "baseline_age": 18})["ban"]["until_age"] == 17
    always = put_mark(c, 5, ban={"scope": "always"})["ban"]
    assert always["scope"] == "always" and always["until_age"] is None


def test_a_seventeen_year_old_can_only_be_banned_for_every_age():
    c, _ = client()
    c.put("/api/profile", json={**PROFILE, "children_ages": [17]})
    response = c.put("/api/titles/movie/1", json={"name": "X", "ban": {"scope": "age"}})
    assert response.status_code == 422
    assert put_mark(c, 1, ban={"scope": "always"})["ban_active"] is True


def test_age_ban_needs_a_profile():
    c, _ = client()
    response = c.put("/api/titles/movie/1", json={"name": "X", "ban": {"scope": "age"}})
    assert response.status_code == 409


def test_search_hides_active_bans_and_age_bans_lift_with_the_profile():
    c, toolbox = client()
    c.put("/api/profile", json=PROFILE)
    put_mark(c, 1, ban={"scope": "age", "until_age": 8})
    put_mark(c, 2, ban={"scope": "always"})
    put_mark(c, 3, seen=True, liked_adults=True)  # seen and liked never hide a title
    c.post("/api/search", json={})
    assert sorted(toolbox.calls[-1]["hidden"]) == ["movie:1", "movie:2"]

    c.put("/api/profile", json={**PROFILE, "children_ages": [9, 8]})
    c.post("/api/search", json={})
    assert toolbox.calls[-1]["hidden"] == ["movie:2"]
    lifted = {i["key"]: i["ban_active"] for i in c.get("/api/titles").json()["items"]}
    assert lifted == {"movie:1": False, "movie:2": True, "movie:3": False}  # still listed


def test_search_and_chat_leave_out_titles_the_family_did_not_like():
    c, toolbox = client()
    c.put("/api/profile", json=PROFILE)
    put_mark(c, 1, disliked_adults=True)
    put_mark(c, 2, disliked_child=True, seen=True)
    put_mark(c, 3, liked_adults=True)
    c.post("/api/search", json={})
    assert sorted(toolbox.calls[-1]["hidden"]) == ["movie:1", "movie:2"]
    # Taking the dislike back, or turning it into a like, brings the title back.
    put_mark(c, 1, disliked_adults=False)
    put_mark(c, 2, liked_child=True)
    c.post("/api/search", json={})
    assert toolbox.calls[-1]["hidden"] == []


def test_unban_with_null():
    c, toolbox = client()
    c.put("/api/profile", json=PROFILE)
    put_mark(c, 1, ban={"scope": "always"}, seen=True)
    item = put_mark(c, 1, ban=None)
    assert item["ban"] is None and item["seen"] is True
    c.post("/api/search", json={})
    assert toolbox.calls[-1]["hidden"] == []


def test_results_carry_their_marks():
    c, _ = client()
    c.put("/api/profile", json=PROFILE)
    put_mark(c, 1, liked_child=True)
    result = c.post("/api/search", json={}).json()["results"][0]
    assert result["mark"]["liked_child"] is True


def test_chat_hands_bans_to_the_tool_through_session_state():
    runner = FakeRunner([event(tool_output=RESULT), event(text="ok")])
    c, _ = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    put_mark(c, 2, ban={"scope": "always"})
    put_mark(c, 1, seen=True)
    body = c.post("/api/chat", json={"message": "x"}).json()
    assert runner.state_deltas[0]["hidden_titles"] == ["movie:2"]
    assert runner.state_deltas[0]["seen_titles"] == ["movie:1"]
    assert body["results"]["results"][0]["mark"]["seen"] is True


async def test_find_titles_reads_bans_from_state_not_from_the_model():
    from nido.agent.tools import Toolbox

    toolbox = Toolbox(Settings(tmdb_token="t"))
    seen: list[Any] = []

    async def search(**kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs["hidden"])
        return {}

    toolbox.search = search  # type: ignore[method-assign]
    context = SimpleNamespace(state={"hidden_titles": ["movie:2"]})
    await toolbox.find_titles("movie", [4], ["netflix"], tool_context=context)  # type: ignore[arg-type]
    await toolbox.find_titles("movie", [4], ["netflix"])
    assert seen == [["movie:2"], []]


class HeaderAuthenticator:
    """Signs in whoever the Authorization header names; "parent" and "grandma" are allowed."""

    mode = "firebase"

    async def __call__(self, authorization: str | None) -> User:
        uid = authorization or "parent"
        return User(uid=uid, email=f"{uid}@example.com", allowed=uid in {"parent", "grandma"})


def family_client(store: MemoryStore | None = None, settings: Settings | None = None) -> TestClient:
    app = create_app(
        settings or Settings(store="memory", auth="firebase"),
        store=store or MemoryStore(),
        toolbox=FakeToolbox(),
        authenticator=HeaderAuthenticator(),  # type: ignore[arg-type]
    )
    return TestClient(app)


ME, PARTNER, STRANGER = (
    {"Authorization": "parent"},
    {"Authorization": "partner"},
    {"Authorization": "stranger"},
)


def invite(c: TestClient, headers: dict[str, str] = ME) -> str:
    return c.post("/api/family/invites", headers=headers).json()["token"]


def test_every_account_starts_its_own_family_and_existing_data_stays():
    store = MemoryStore()
    asyncio.run(store.put_profile("parent", FamilyProfile(children_ages=[4])))
    c = family_client(store)
    assert c.get("/api/profile", headers=ME).json()["profile"]["children_ages"] == [4]
    family = c.get("/api/family", headers=ME).json()
    assert family["role"] == "owner"
    assert [(m["email"], m["you"]) for m in family["members"]] == [("parent@example.com", True)]
    # Anyone else signing in gets an empty family of their own, never someone else's data.
    assert c.get("/api/profile", headers=PARTNER).json()["profile"] is None
    assert c.get("/api/family", headers=PARTNER).json()["role"] == "owner"


def test_an_invite_shares_profile_watchlist_and_marks_and_works_once():
    c = family_client()
    c.put("/api/profile", json=PROFILE, headers=ME)
    token = invite(c)
    assert c.post(f"/api/invites/{token}", headers=PARTNER).json()["joined"] is True
    # Opening the same link again is harmless for a member, useless for anyone else.
    assert c.post(f"/api/invites/{token}", headers=PARTNER).json()["joined"] is False
    assert c.post(f"/api/invites/{token}", headers=STRANGER).status_code == 410

    assert c.get("/api/profile", headers=PARTNER).json()["profile"]["children_ages"] == [9, 6]
    put_mark(c, 7, seen=True)  # as parent
    c.put("/api/watchlist/movie/8", json={"name": "Up"}, headers=PARTNER)
    assert [
        i["title"]["tmdb_id"] for i in c.get("/api/titles", headers=PARTNER).json()["items"]
    ] == [7]
    assert [i["title"]["tmdb_id"] for i in c.get("/api/watchlist", headers=ME).json()["items"]] == [
        8
    ]
    roles = {m["email"]: m["role"] for m in c.get("/api/family", headers=PARTNER).json()["members"]}
    assert roles == {"parent@example.com": "owner", "partner@example.com": "member"}


def test_unknown_and_expired_invites_are_gone():
    store = MemoryStore()
    c = family_client(store)
    assert c.post("/api/invites/nope", headers=PARTNER).status_code == 410
    token = invite(c)
    store._invites[token] = store._invites[token].model_copy(
        update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)}
    )
    assert c.post(f"/api/invites/{token}", headers=PARTNER).status_code == 410


def test_only_the_owner_removes_members_and_the_owner_cannot_leave():
    c = family_client()
    c.post(f"/api/invites/{invite(c)}", headers=PARTNER)
    c.post(f"/api/invites/{invite(c)}", headers=STRANGER)
    assert c.delete("/api/family/members/stranger", headers=PARTNER).status_code == 403
    assert c.delete("/api/family/members/parent", headers=ME).status_code == 409
    assert c.delete("/api/family/members/stranger", headers=ME).json() == {"ok": True}
    # Removed, they are back in a family of their own.
    assert c.get("/api/profile", headers=STRANGER).json()["profile"] is None
    # A member may leave on their own.
    assert c.delete("/api/family/members/partner", headers=PARTNER).json() == {"ok": True}
    assert c.get("/api/family", headers=PARTNER).json()["role"] == "owner"


def test_a_removed_member_cannot_come_back_with_their_old_link():
    c = family_client()
    token = invite(c)
    c.post(f"/api/invites/{token}", headers=PARTNER)
    c.delete("/api/family/members/partner", headers=ME)
    assert c.post(f"/api/invites/{token}", headers=PARTNER).status_code == 410
    assert c.get("/api/profile", headers=PARTNER).json()["profile"] is None


def test_a_member_of_a_shared_family_must_leave_before_joining_another():
    c = family_client()
    grandma = {"Authorization": "grandma"}  # also on the allowlist, with a family of her own
    c.post(f"/api/invites/{invite(c, grandma)}", headers=PARTNER)
    response = c.post(f"/api/invites/{invite(c)}", headers=PARTNER)
    assert response.status_code == 409 and "leave" in response.json()["detail"]
    # The refused link was not spent: after leaving, it still works.
    token = invite(c)
    assert c.post(f"/api/invites/{token}", headers=PARTNER).status_code == 409
    c.delete("/api/family/members/partner", headers=PARTNER)
    assert c.post(f"/api/invites/{token}", headers=PARTNER).json()["joined"] is True


def test_title_details_open_a_saved_title_with_its_marks_and_no_quota():
    c, toolbox = client()
    assert c.get("/api/titles/movie/1").status_code == 409
    c.put("/api/profile", json=PROFILE)
    c.put("/api/titles/movie/1", json={"name": "Paddington 2", "liked_child": True})
    result = c.get("/api/titles/movie/1").json()["result"]
    assert result["tmdb_id"] == 1 and result["mark"]["liked_child"] is True
    assert toolbox.calls[-1] == {"details": ("movie", 1), "regions": ["SE", "NO"]}
    c.put("/api/watchlist/tv/2", json={"name": "Bluey"})
    assert c.get("/api/titles/tv/2").json()["result"]["mark"] is None
    assert c.get("/api/titles/book/2").status_code == 422


def test_title_details_only_open_saved_or_marked_titles():
    c, toolbox = client()
    c.put("/api/profile", json=PROFILE)
    assert c.get("/api/titles/movie/99").status_code == 404
    assert not any("details" in call for call in toolbox.calls)


def test_title_details_open_a_poster_of_a_related_list():
    c, _ = client()
    c.put("/api/profile", json=PROFILE)
    assert c.get("/api/titles/movie/5?via=movie:1").json()["result"]["tmdb_id"] == 5
    assert c.get("/api/titles/movie/6?via=movie:1").status_code == 404
    assert c.get("/api/titles/movie/5?via=movie:2").status_code == 404
    assert c.get("/api/titles/movie/5?via=nonsense").status_code == 422


def test_related_titles_follow_the_family_and_whoever_watches():
    c, toolbox = client()
    assert c.get("/api/titles/movie/1/related/similar").status_code == 409
    c.put("/api/profile", json=PROFILE)
    put_mark(c, 7, ban={"scope": "always"})
    body = c.get("/api/titles/movie/1/related/similar").json()
    assert body["items"] == [{"media_type": "movie", "tmdb_id": 5}]
    assert toolbox.calls[-1] == {
        "related": ("similar", "movie", 1),
        "ages": [9, 6],
        "hidden": ["movie:7"],
    }
    c.get("/api/titles/movie/1/related/collection?age=9")
    assert toolbox.calls[-1]["ages"] == [9]
    # Only one of the family's own children: the page cannot ask for an older audience.
    assert c.get("/api/titles/movie/1/related/similar?age=16").status_code == 422
    assert c.get("/api/titles/movie/1/related/sequels").status_code == 422


def test_related_titles_have_their_own_daily_limit_and_leave_searches_alone():
    c, _ = client(settings=Settings(store="memory", auth="none", max_related_per_day=2))
    c.put("/api/profile", json=PROFILE)
    assert c.get("/api/titles/movie/1/related/similar").status_code == 200
    assert c.get("/api/titles/movie/1/related/collection").status_code == 200
    over = c.get("/api/titles/movie/1/related/similar", headers={"X-Nido-Locale": "es"})
    assert over.status_code == 429 and "Vuelven mañana" in over.json()["detail"]
    assert c.post("/api/search", json={"media_type": "movie"}).json()["quota"]["used"] == 1


def test_title_languages_are_off_without_a_key_and_per_family_otherwise():
    off = Settings(store="memory", auth="none", streaming_key=None)
    c, _ = client(settings=off)
    assert c.get("/api/titles/movie/1/languages").json() == {"enabled": False, "regions": []}

    asked: list[tuple[str, int, str]] = []

    async def fetch(media_type: str, tmdb_id: int, region: str):
        asked.append((media_type, tmdb_id, region))
        return [{"service": "netflix", "name": "Netflix", "audios": ["eng"], "subtitles": []}]

    settings = Settings(store="memory", auth="none", max_family_language_lookups_per_day=1)
    store = MemoryStore()
    c, _ = client(
        settings=settings, store=store, languages=server.Languages(settings, store, fetch)
    )
    assert c.get("/api/titles/movie/1/languages").status_code == 409
    c.put("/api/profile", json=PROFILE)
    body = c.get("/api/titles/movie/1/languages").json()
    assert [r["region"] for r in body["regions"]] == ["SE", "NO"]
    assert body["regions"][0]["services"][0]["audios"] == ["eng"]
    # The family's one lookup went to SE; NO waits for tomorrow, and cached SE stays free.
    assert body["regions"][1]["status"] == "over_limit"
    assert asked == [("movie", 1, "SE")]
    again = c.get("/api/titles/movie/1/languages").json()
    assert again["regions"][0]["services"] and len(asked) == 1


def test_chat_answers_in_the_page_language_and_translates_the_cards():
    card = {**RESULT["results"][0], "why": ["Included in your subscriptions."]}
    found = {**RESULT, "results": [card]}
    runner = FakeRunner([event(tool_output=found), event(text="Paddington 2")])
    c, _ = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    body = c.post(
        "/api/chat", json={"message": "algo divertido"}, headers={"X-Nido-Locale": "es"}
    ).json()
    assert runner.state_deltas[0]["language"].startswith("Spanish")
    assert body["results"]["results"][0]["why"] == ["Incluida en tus suscripciones."]
    c.post("/api/chat", json={"message": "something fun"})
    assert runner.state_deltas[1]["language"] == "English"
    assert [d["locale"] for d in runner.state_deltas] == ["es", "en"]


def _shortlist(kind: str, n: int) -> list[dict[str, Any]]:
    return [{"title": f"{kind} {i}", "media_type": kind, "tmdb_id": i} for i in range(1, n + 1)]


class DailyToolbox(FakeToolbox):
    async def search(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"regions": ["SE"], "results": _shortlist(kwargs["media_type"], 20)}


def test_daily_picks_build_once_and_are_free():
    c, toolbox = client(toolbox=DailyToolbox())
    assert c.get("/api/daily").status_code == 409  # no profile yet
    c.put("/api/profile", json=PROFILE)
    first = c.get("/api/daily").json()
    assert len(first["results"]) == 12
    assert "quota" not in first  # free, and not shown as used
    kinds = {call["media_type"] for call in toolbox.calls}
    assert kinds == {"movie", "tv"}
    assert all(call["released_since"] == datetime.now(UTC).year - 5 for call in toolbox.calls)
    # Movies and series take turns.
    assert [r["media_type"] for r in first["results"][:4]] == ["movie", "tv", "movie", "tv"]
    calls = len(toolbox.calls)
    again = c.get("/api/daily").json()
    assert len(toolbox.calls) == calls  # served from the cache
    assert again["results"] == first["results"]
    assert c.post("/api/search", json={}).json()["quota"]["used"] == 1


def test_daily_movie_picks_start_at_40_minutes_like_find():
    c, toolbox = client(toolbox=DailyToolbox())
    c.put("/api/profile", json={**PROFILE, "max_runtime_min": 120})
    c.get("/api/daily")
    by_kind = {call["media_type"]: call for call in toolbox.calls}
    assert by_kind["movie"]["min_runtime_min"] == 40  # no 15-minute special among the films
    assert by_kind["movie"]["max_runtime_min"] == 120
    assert by_kind["tv"]["min_runtime_min"] is None  # episodes have no minimum


def test_daily_movie_picks_are_shorts_when_the_default_length_asks_for_them():
    c, toolbox = client(toolbox=DailyToolbox())
    c.put("/api/profile", json={**PROFILE, "max_runtime_min": 30})
    c.get("/api/daily")
    movie = next(call for call in toolbox.calls if call["media_type"] == "movie")
    assert movie["min_runtime_min"] is None
    assert movie["max_runtime_min"] == 30


def test_daily_picks_renew_with_time_not_with_profile_edits(monkeypatch):
    import nido.store

    c, toolbox = client(toolbox=DailyToolbox())
    c.put("/api/profile", json=PROFILE)
    c.get("/api/daily")
    calls = len(toolbox.calls)
    c.put("/api/profile", json={**PROFILE, "services": ["netflix"]})
    c.get("/api/daily")
    assert len(toolbox.calls) == calls  # an edit keeps the current picks
    later = datetime.now(UTC) + timedelta(hours=12, minutes=1)
    monkeypatch.setattr(nido.store, "_now", lambda: later)
    rebuilt = c.get("/api/daily").json()
    assert len(toolbox.calls) == calls + 2  # 12 hours on, built again with the new profile
    assert "quota" not in rebuilt


def test_daily_picks_rebuild_at_once_when_the_ages_change():
    c, toolbox = client(toolbox=DailyToolbox())
    c.put("/api/profile", json=PROFILE)
    c.get("/api/daily")
    calls = len(toolbox.calls)
    c.put("/api/profile", json={**PROFILE, "children_ages": [9, 4]})
    rebuilt = c.get("/api/daily").json()
    assert len(toolbox.calls) == calls + 2
    assert toolbox.calls[-1]["children_ages"] == [9, 4]
    assert "quota" not in rebuilt  # still free


def test_daily_picks_drop_banned_and_seen_titles_without_a_rebuild():
    c, toolbox = client(toolbox=DailyToolbox())
    c.put("/api/profile", json=PROFILE)
    first = c.get("/api/daily").json()["results"]
    seen, banned = first[0], first[1]
    c.put(
        f"/api/titles/{seen['media_type']}/{seen['tmdb_id']}",
        json={"name": seen["title"], "seen": True},
    )
    c.put(
        f"/api/titles/{banned['media_type']}/{banned['tmdb_id']}",
        json={"name": banned["title"], "ban": {"scope": "always"}},
    )
    calls = len(toolbox.calls)
    later = c.get("/api/daily").json()["results"]
    assert len(toolbox.calls) == calls
    keys = {(r["media_type"], r["tmdb_id"]) for r in later}
    assert (seen["media_type"], seen["tmdb_id"]) not in keys
    assert (banned["media_type"], banned["tmdb_id"]) not in keys
    assert len(later) == 12


def test_daily_picks_rotate_by_build_and_fill_from_the_other_type():
    from nido.server import daily_picks

    morning, evening = datetime(2026, 11, 2, 8, tzinfo=UTC), datetime(2026, 11, 2, 20, tzinfo=UTC)
    built = {"movie": _shortlist("movie", 20), "tv": _shortlist("tv", 20)}
    first = daily_picks(built, family="f", built_at=morning, skip=set())
    assert first == daily_picks(built, family="f", built_at=morning, skip=set())
    assert first != daily_picks(built, family="f", built_at=evening, skip=set())
    few = daily_picks(
        {"movie": _shortlist("movie", 20), "tv": _shortlist("tv", 2)},
        family="f",
        built_at=morning,
        skip=set(),
    )
    assert len(few) == 12
    assert sum(r["media_type"] == "tv" for r in few) == 2
    assert daily_picks({}, family="f", built_at=morning, skip=set()) == []


def test_daily_picks_are_an_extra_search_on_top_of_the_quota():
    settings = Settings(store="memory", auth="none", max_searches_per_day=1)
    c, _ = client(toolbox=DailyToolbox(), settings=settings)
    c.put("/api/profile", json=PROFILE)
    assert c.post("/api/search", json={}).status_code == 200
    assert len(c.get("/api/daily").json()["results"]) == 12  # still free with no searches left


def test_daily_picks_are_built_per_language():
    c, toolbox = client(toolbox=DailyToolbox())
    c.put("/api/profile", json=PROFILE)
    c.get("/api/daily")
    assert {call["locale"] for call in toolbox.calls} == {"en"}
    calls = len(toolbox.calls)
    c.get("/api/daily", headers={"X-Nido-Locale": "es"})
    assert len(toolbox.calls) == calls + 2  # Spanish titles are their own build
    assert {call["locale"] for call in toolbox.calls[calls:]} == {"es"}
    c.get("/api/daily", headers={"X-Nido-Locale": "es"})
    assert len(toolbox.calls) == calls + 2


def test_search_asks_for_the_page_language():
    c, toolbox = client()
    c.put("/api/profile", json=PROFILE)
    c.post("/api/search", json={}, headers={"X-Nido-Locale": "pt"})
    assert toolbox.calls[-1]["locale"] == "pt"


def test_chat_without_text_or_titles_says_so_instead_of_answering_nothing():
    c, _ = client(runner=FakeRunner([]))
    empty = c.post("/api/chat", json={"message": "x"}, headers={"X-Nido-Locale": "es"})
    assert empty.status_code == 502 and "sin respuesta" in empty.json()["detail"]


def test_chat_tool_error_never_replaces_the_cards():
    runner = FakeRunner(
        [
            event(tool_output=RESULT),
            event(tool_output={"error": "TMDB timed out"}),
            event(text="Try Paddington 2."),
        ]
    )
    c, _ = client(runner=runner)
    body = c.post("/api/chat", json={"message": "x"}).json()
    assert body["results"]["regions"] and body["results"]["results"][0]["title"] == "Paddington 2"


def test_chat_with_only_a_tool_error_has_no_cards():
    runner = FakeRunner([event(tool_output={"error": "boom"}), event(text="Sorry, try again.")])
    c, _ = client(runner=runner)
    body = c.post("/api/chat", json={"message": "x"}).json()
    assert body["reply"] == "Sorry, try again." and body["results"] is None


async def test_find_titles_tags_seen_titles_and_lists_them_after_new_ones():
    from nido.agent.tools import Toolbox

    toolbox = Toolbox(Settings(tmdb_token="t"))

    async def search(**kwargs: Any) -> dict[str, Any]:
        return {
            "regions": ["SE"],
            "results": [
                {"media_type": "movie", "tmdb_id": 1, "title": "Seen one"},
                {"media_type": "movie", "tmdb_id": 2, "title": "New one"},
            ],
        }

    toolbox.search = search  # type: ignore[method-assign]
    context = SimpleNamespace(state={"seen_titles": ["movie:1"]})
    out = await toolbox.find_titles("movie", [4], ["netflix"], tool_context=context)  # type: ignore[arg-type]
    assert [(r["title"], r.get("seen")) for r in out["results"]] == [
        ("New one", None),
        ("Seen one", True),
    ]
    plain = await toolbox.find_titles("movie", [4], ["netflix"])
    assert [r["title"] for r in plain["results"]] == ["Seen one", "New one"]


def test_chat_starts_from_the_page_filters():
    runner = FakeRunner([event(tool_output=RESULT), event(text="Paddington 2")])
    c, _ = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    filters = {"media_type": "tv", "genres": ["Animation"], "max_runtime_min": None}
    body = c.post("/api/chat", json={"message": "christmas", "filters": filters}).json()
    assert runner.state_deltas[0]["filters"] == "media_type: tv; genres: ['Animation']"
    assert body["from_filters"] is False
    # find_titles gets them too, so a filter the model leaves out still applies.
    assert runner.state_deltas[0]["page_filters"] == {"media_type": "tv", "genres": ["Animation"]}
    c.post("/api/chat", json={"message": "christmas"})
    assert runner.state_deltas[1]["filters"] == ""
    assert runner.state_deltas[1]["page_filters"] is None


def test_chat_says_when_the_theme_found_nothing():
    themed = {**RESULT, "themes_without_matches": ["christmas"]}
    runner = FakeRunner([event(tool_output=themed), event(text="Paddington 2")])
    c, _ = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    headers = {"X-Nido-Locale": "es"}
    body = c.post("/api/chat", json={"message": "navidad"}, headers=headers).json()
    assert body["note"].startswith("Nada de ese tema")
    assert body["results"]["results"][0]["title"] == "Paddington 2"


def test_chat_that_searched_nothing_shows_the_filter_picks():
    runner = FakeRunner([event(text="Movies or series?")])
    c, toolbox = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    filters = {"media_type": "tv", "max_runtime_min": None}
    body = c.post(
        "/api/chat", json={"message": "christmas", "filters": filters, "watching": [1]}
    ).json()
    assert body["from_filters"] is True
    assert body["results"]["results"][0]["title"] == "Paddington 2"
    call = toolbox.calls[-1]
    assert call["media_type"] == "tv" and call["max_runtime_min"] is None
    assert call["children_ages"] == [6]
    # The filter picks are part of the question: they do not count as a search.
    assert c.post("/api/search", json={}).json()["quota"]["used"] == 1


def test_chat_search_that_found_nothing_stays_empty():
    empty = {"regions": ["SE"], "results": [], "near_misses": []}
    runner = FakeRunner([event(tool_output=empty), event(text="Nothing fits.")])
    c, toolbox = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    body = c.post("/api/chat", json={"message": "x", "filters": {"media_type": "movie"}}).json()
    assert body["from_filters"] is False and body["results"]["results"] == []
    # Only the name search ran, never the page filters' search.
    assert [next(iter(call)) for call in toolbox.calls] == ["look_up"]


def test_the_day_a_title_was_seen_is_kept_until_seen_is_taken_back():
    c, _ = client()
    first = put_mark(c, seen=True)["seen_at"]
    assert first is not None
    # Later marks, Seen sent again included, keep the day it was first seen.
    put_mark(c, liked_child=True)
    assert put_mark(c, seen=True, rewatch=True)["seen_at"] == first
    assert put_mark(c, seen=False)["seen_at"] is None
    # On repeat alone marks it seen, so it dates it too.
    assert put_mark(c, rewatch=True)["seen_at"] is not None
    c.put("/api/watchlist/movie/1", json={"name": "Paddington 2"})
    [mark] = c.get("/api/titles").json()["items"]
    assert (mark["seen"], mark["seen_at"]) == (False, None)


IVY = {"title": "Eva y Beba", "media_type": "movie", "tmdb_id": 862558}


def test_a_short_question_is_searched_as_a_title_name_too():
    # "ivy and bean" was looked up among series and found nothing; it is a movie.
    empty = {"regions": ["SE"], "results": [], "near_misses": [], "not_found": "Ivy + Bean"}
    runner = FakeRunner([event(tool_output=empty), event(text="No lo encontré.")])
    c, toolbox = client(runner=runner)
    toolbox.named = {"ivy and bean": [IVY]}
    c.put("/api/profile", json=PROFILE)
    body = c.post("/api/chat", json={"message": "ivy and bean"}).json()
    assert [r["tmdb_id"] for r in body["results"]["results"]] == [862558]
    call = toolbox.calls[0]
    assert call["look_up"] == "ivy and bean" and call["named_only"] is True
    assert call["children_ages"] == PROFILE["children_ages"]
    logged = c.get("/api/quality").json()["items"][0]["tools"][-1]
    assert logged["name"] == "title_search" and logged["found"]["results"] == 1


def test_titles_named_like_the_question_come_before_the_models_picks():
    runner = FakeRunner([event(tool_output=RESULT), event(text="Paddington 2")])
    c, toolbox = client(runner=runner)
    toolbox.named = {"eva": [IVY]}
    c.put("/api/profile", json=PROFILE)
    body = c.post("/api/chat", json={"message": "eva"}).json()
    assert [r["tmdb_id"] for r in body["results"]["results"]] == [862558, 1]


def test_a_long_question_is_not_searched_as_a_name():
    runner = FakeRunner([event(tool_output=RESULT), event(text="Paddington 2")])
    c, toolbox = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    c.post("/api/chat", json={"message": "something funny for a rainy sunday afternoon please"})
    assert toolbox.calls == []


def test_a_name_found_answers_even_when_the_model_fails():
    c, toolbox = client(runner=FakeRunner([], fail=RuntimeError("503 overloaded")))
    toolbox.named = {"eva y beba": [IVY]}
    c.put("/api/profile", json=PROFILE)
    response = c.post("/api/chat", json={"message": "eva y beba"})
    assert response.status_code == 200
    assert [r["tmdb_id"] for r in response.json()["results"]["results"]] == [862558]


OLDER = {"title": "Ivy", "media_type": "movie", "tmdb_id": 77, "misses": ["Rated 15+."]}


def test_name_matches_that_do_not_fit_come_apart_from_the_cards():
    runner = FakeRunner([event(tool_output=RESULT), event(text="Paddington 2")])
    c, toolbox = client(runner=runner)
    toolbox.named = {"ivy": [IVY]}
    toolbox.name_misses = {"ivy": [OLDER, {**IVY, "misses": ["x"]}]}
    c.put("/api/profile", json=PROFILE)
    body = c.post("/api/chat", json={"message": "ivy", "filters": {"media_type": "tv"}}).json()
    assert [r["tmdb_id"] for r in body["results"]["results"]] == [862558, 1]
    # A title already among the cards is not listed again as a miss.
    assert [r["tmdb_id"] for r in body["results"]["name_misses"]] == [77]
    assert toolbox.calls[0]["page_media_type"] == "tv"


def test_name_matches_that_do_not_fit_stay_above_the_filters_picks():
    runner = FakeRunner([event(text="¿Qué buscas?")])
    c, toolbox = client(runner=runner)
    toolbox.name_misses = {"ivy": [OLDER]}
    c.put("/api/profile", json=PROFILE)
    body = c.post("/api/chat", json={"message": "ivy", "filters": {"media_type": "movie"}}).json()
    assert body["from_filters"] is True
    assert [r["tmdb_id"] for r in body["results"]["results"]] == [1]
    assert [r["tmdb_id"] for r in body["results"]["name_misses"]] == [77]


def _edit_ages(c: TestClient, ages: list[int]) -> dict[str, Any]:
    c.put("/api/profile", json={**PROFILE, "children_ages": ages})
    response = c.get("/api/daily")
    assert response.status_code == 200
    return response.json()


class AgedToolbox(FakeToolbox):
    """Titles named after the youngest age they were found for."""

    async def search(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        kind, youngest = kwargs["media_type"], min(kwargs["children_ages"])
        found = [{"title": f"for {youngest}", "media_type": kind, "tmdb_id": youngest}]
        return {"regions": ["SE"], "results": found}


def _titles(body: dict[str, Any]) -> set[str]:
    return {r["title"] for r in body["results"]}


def test_daily_builds_stop_at_the_bound_and_fall_back_to_the_newest_safe_picks():
    settings = Settings(store="memory", auth="none", max_daily_builds_per_day=3)
    c, toolbox = client(settings=settings, toolbox=AgedToolbox())
    for age in (4, 7, 12):
        assert _titles(_edit_ages(c, [age])) == {f"for {age}"}
    assert len(toolbox.calls) == 6
    assert _titles(_edit_ages(c, [13])) == {"for 12"}
    # Newest that is safe, never the newer picks made for an older child.
    assert _titles(_edit_ages(c, [9])) == {"for 7"}
    assert _titles(_edit_ages(c, [15, 5])) == {"for 4"}
    assert _edit_ages(c, [3])["results"] == []
    assert len(toolbox.calls) == 6
    assert _titles(_edit_ages(c, [7])) == {"for 7"}  # its own picks are still cached
    assert c.post("/api/search", json={}).json()["quota"]["used"] == 1


def test_daily_fallback_keeps_the_page_language_and_drops_banned_titles():
    settings = Settings(store="memory", auth="none", max_daily_builds_per_day=1)
    c, _ = client(settings=settings, toolbox=AgedToolbox())
    _edit_ages(c, [6])
    assert c.get("/api/daily", headers={"X-Nido-Locale": "es"}).json()["results"] == []
    c.put("/api/titles/movie/6", json={"name": "x", "ban": {"scope": "always"}})
    assert [r["media_type"] for r in _edit_ages(c, [8])["results"]] == ["tv"]


def test_daily_fallback_ends_after_two_days(monkeypatch):
    import nido.store

    settings = Settings(store="memory", auth="none", max_daily_builds_per_day=1)
    c, _ = client(settings=settings, toolbox=AgedToolbox())
    _edit_ages(c, [6])
    for hours, expected in ((47, {"for 6"}), (49, set())):
        later = datetime.now(UTC) + timedelta(hours=hours)
        monkeypatch.setattr(nido.store, "_now", lambda later=later: later)
        assert _titles(c.get("/api/daily").json()) == expected


def test_families_share_a_daily_cap_and_allowlisted_ones_stay_out_of_it():
    settings = Settings(
        store="memory",
        auth="firebase",
        allowed_emails=("parent@example.com",),
        max_searches_per_day=2,
        global_searches_per_day=3,
    )
    c = family_client(settings=settings)
    other = {"Authorization": "other"}
    for who in (ME, STRANGER, other):
        c.put("/api/profile", json=PROFILE, headers=who)

    def search(who: dict[str, str], locale: str = "en"):
        return c.post("/api/search", json={}, headers={**who, "X-Nido-Locale": locale})

    for _ in range(5):
        assert search(ME).status_code == 200  # no limit, and none of it counts for the others
    assert [search(STRANGER).status_code for _ in range(4)] == [200, 200, 429, 429]
    assert "Retry-After" not in search(STRANGER).headers  # the family's own quota
    # What the stranger was refused left the shared cap alone: one search remains.
    assert search(other).status_code == 200
    over = search(other, "es")
    assert over.status_code == 429 and "todas las familias" in over.json()["detail"]
    assert 0 < int(over.headers["Retry-After"]) <= 86400
    assert search(ME).status_code == 200
    # Each kind has its own cap.
    assert c.get("/api/titles/movie/1/related/similar", headers=other).status_code == 200


def test_the_shared_cap_on_daily_builds_leaves_the_page_without_picks_not_broken():
    settings = Settings(store="memory", auth="firebase", global_daily_builds_per_day=1)
    c = family_client(settings=settings)
    for who, count in ((ME, 1), (STRANGER, 0)):
        c.put("/api/profile", json=PROFILE, headers=who)
        body = c.get("/api/daily", headers=who)
        assert body.status_code == 200 and (len(body.json()["results"]) > 0) == bool(count)


def test_one_person_keeps_a_pace_per_minute(monkeypatch):
    now = datetime(2026, 1, 1, 12, 0, 30, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return now

    monkeypatch.setattr(server, "datetime", Clock)
    c = family_client(settings=Settings(store="memory", auth="firebase", max_requests_per_minute=2))
    for who in (ME, STRANGER, PARTNER):
        c.put("/api/profile", json=PROFILE, headers=who)

    def search(who: dict[str, str]):
        return c.post("/api/search", json={}, headers=who)

    assert [search(STRANGER).status_code for _ in range(2)] == [200, 200]
    over = c.get("/api/titles/movie/1/related/similar", headers=STRANGER)  # one pace for all
    assert over.status_code == 429 and over.headers["Retry-After"] == "60"
    assert search(PARTNER).status_code == 200
    assert [search(ME).status_code for _ in range(3)] == [200] * 3  # allowlisted
    now += timedelta(minutes=1)
    assert search(STRANGER).json()["quota"]["used"] == 3  # the refused one never counted
