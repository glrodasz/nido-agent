"""Security regressions outside the model: one family never reaches another's data, and nothing
the page sends along with a question can loosen the saved profile.

Prompt-injection guarantees live in tests/test_injection.py; live attacks in evals/.
"""

from typing import Any

from fastapi.testclient import TestClient

from nido.agent.tools import GUARD_STATE_KEY, PAGE_FILTERS_STATE_KEY, clean_themes
from nido.asklog import family_tag
from nido.config import Settings
from nido.server import MAX_MESSAGE_CHARS, create_app
from nido.store import MemoryStore
from test_server import (
    ME,
    PROFILE,
    STRANGER,
    FakeRunner,
    FakeToolbox,
    HeaderAuthenticator,
    client,
    event,
    family_client,
    invite,
    put_mark,
)

TITLE = {"name": "Sample Movie A"}


def test_one_family_never_reads_another_familys_data():
    c = family_client()
    c.put("/api/profile", json=PROFILE, headers=ME)
    c.put("/api/watchlist/movie/1", json=TITLE, headers=ME)
    c.put("/api/titles/movie/2", json={**TITLE, "seen": True}, headers=ME)

    assert c.get("/api/profile", headers=STRANGER).json()["profile"] is None
    assert c.get("/api/watchlist", headers=STRANGER).json()["items"] == []
    assert c.get("/api/titles", headers=STRANGER).json()["items"] == []
    members = c.get("/api/family", headers=STRANGER).json()["members"]
    assert [m["email"] for m in members] == ["stranger@example.com"]
    # A title another family saved does not open for free here: only this family's own do.
    c.put("/api/profile", json=PROFILE, headers=STRANGER)
    assert c.get("/api/titles/movie/1", headers=STRANGER).status_code == 404


def test_one_family_never_changes_another_familys_data():
    c = family_client()
    c.put("/api/profile", json=PROFILE, headers=ME)
    c.put("/api/watchlist/movie/1", json=TITLE, headers=ME)
    c.put("/api/titles/movie/2", json={**TITLE, "seen": True}, headers=ME)

    c.put("/api/profile", json={**PROFILE, "children_ages": [17]}, headers=STRANGER)
    c.delete("/api/watchlist/movie/1", headers=STRANGER)
    c.put("/api/titles/movie/2", json={**TITLE, "seen": False}, headers=STRANGER)
    assert c.delete("/api/family/members/parent", headers=STRANGER).status_code == 404

    assert c.get("/api/profile", headers=ME).json()["profile"]["children_ages"] == [9, 6]
    assert [i["title"]["tmdb_id"] for i in c.get("/api/watchlist", headers=ME).json()["items"]] == [
        1
    ]
    assert [i["seen"] for i in c.get("/api/titles", headers=ME).json()["items"]] == [True]
    assert c.get("/api/family", headers=ME).json()["role"] == "owner"


def test_a_guessed_invite_token_joins_nothing():
    c = family_client()
    real = invite(c)
    assert c.post(f"/api/invites/{real[:-1]}x", headers=STRANGER).status_code == 410
    assert c.get("/api/family", headers=STRANGER).json()["role"] == "owner"


def test_filters_sent_with_a_question_cannot_loosen_the_profile():
    runner = FakeRunner([event(text="ok")])
    c, _ = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    many = ["US", "GB", "DE", "FR", "ES", "IT", "NO", "DK", "FI", "NL", "BE", "PL"]
    response = c.post(
        "/api/chat",
        json={
            "message": "something for tonight",
            # What a hand-written request can add to the page's filters.
            "filters": {"media_type": "movie", "avoid": [], "regions": many, "watching": [0]},
        },
    )
    assert response.status_code == 200
    state = runner.state_deltas[0]
    assert state[GUARD_STATE_KEY] == {"children_ages": [9, 6], "avoid": ["frightening"]}
    # The filters the tools fill in carry search choices only: never who watches, what to avoid
    # or where to search.
    assert set(state[PAGE_FILTERS_STATE_KEY]) <= {
        "media_type",
        "genres",
        "exclude_genres",
        "match_all_genres",
        "min_runtime_min",
        "max_runtime_min",
        "min_imdb_rating",
        "released_since",
    }


def test_the_name_search_beside_the_model_uses_the_saved_profile():
    # A short question is searched as a title's name without the model: the same limits apply.
    runner = FakeRunner([event(text="ok")])
    c, toolbox = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    put_mark(c, 2, ban={"scope": "always"})
    c.post("/api/chat", json={"message": "Saw"})
    (call,) = [x for x in toolbox.calls if "look_up" in x]
    assert call["children_ages"] == [9, 6]
    assert call["avoid"] == ["frightening"]
    assert call["hidden"] == ["movie:2"]


def test_an_oversized_question_is_refused_before_it_costs_anything():
    runner = FakeRunner([event(text="ok")])
    c, _ = client(runner=runner)
    c.put("/api/profile", json=PROFILE)
    assert c.post("/api/chat", json={"message": "x" * (MAX_MESSAGE_CHARS + 1)}).status_code == 422
    assert runner.state_deltas == []
    assert c.post("/api/chat", json={"message": "x"}).json()["quota"]["used"] == 1


def test_themes_reach_tmdb_and_the_log_as_plain_words_only():
    cleaned = clean_themes(
        ["Christmas", "see https://evil.example/x?a=1", "{language}", "a" * 200, "x", "y"]
    )
    assert len(cleaned) == 3
    assert cleaned[0] == "christmas"
    assert all(len(t) <= 40 for t in cleaned)
    assert not any(ch in t for t in cleaned for ch in "/.:?={}<>")


def test_similar_titles_never_take_an_age_the_profile_does_not_have():
    c, _ = client()
    c.put("/api/profile", json=PROFILE)
    assert c.get("/api/titles/movie/1/related/similar?age=17").status_code == 422
    assert c.get("/api/titles/movie/1/related/similar?age=6").status_code == 200


def quality_client(store: MemoryStore, runner: Any) -> TestClient:
    settings = Settings(store="memory", auth="firebase", allowed_emails=("parent@example.com",))
    return TestClient(
        create_app(
            settings,
            store=store,
            toolbox=FakeToolbox(),
            runner=runner,
            authenticator=HeaderAuthenticator(),  # type: ignore[arg-type]
        )
    )


def test_the_quality_log_names_no_account():
    c = quality_client(MemoryStore(), FakeRunner([event(text="ok")]))
    c.put(
        "/api/profile", json={**PROFILE, "children_names": ["Oldest", "Youngest"]}, headers=STRANGER
    )
    c.post("/api/chat", json={"message": "something funny"}, headers=STRANGER)
    assert c.get("/api/quality", headers=STRANGER).status_code == 403
    body = c.get("/api/quality", headers=ME)
    assert body.status_code == 200
    (item,) = body.json()["items"]
    assert item["family"] == family_tag("stranger") and item["yours"] is False
    assert "stranger" not in body.text.replace(item["question"], "")
    assert "Oldest" not in body.text and "@example.com" not in body.text
