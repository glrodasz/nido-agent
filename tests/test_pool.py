from types import SimpleNamespace

from nido.agent import tools as tools_module
from nido.agent.tools import Toolbox
from nido.config import Settings
from nido.models import FamilyProfile, MediaType
from test_ranking import make

PROFILE = FamilyProfile(children_ages=[4], services=["netflix"])


def toolbox(
    pages: dict[int, list[int]],
    too_old: set[int],
    calls: list,
    genres: dict[int, list[str]] | None = None,
    themed: dict[int, list[int]] | None = None,
) -> Toolbox:
    """Discover serves `pages` (`themed` when the search has keywords); titles in `too_old` are
    rated 15+; `genres` by title id."""
    genres = genres or {}
    box = Toolbox(Settings(tmdb_token="t"))

    async def discover(
        tmdb,
        kind,
        region,
        profile,
        genre_ids,
        page,
        released_since=None,
        without_genre_ids=None,
        all_genres=False,
        keyword_ids=None,
    ):
        if keyword_ids:
            calls.append(("keywords", keyword_ids))
            if themed is not None:
                return themed.get(page, [])
        if all_genres:
            calls.append("all")
        calls.append(page)
        if released_since:
            calls.append(("since", released_since))
        if genre_ids or without_genre_ids:
            calls.append(("genres", genre_ids, without_genre_ids))
        return pages.get(page, [])

    async def candidate(kind, tmdb_id, regions):
        c = make(tmdb_id, min_age=15 if tmdb_id in too_old else 0)
        c.title.genres = genres.get(tmdb_id, [])
        return c

    async def genre_list(kind):
        return {"Animation": 16, "Comedy": 35, "Family": 10751}

    async def rate(candidate):
        calls.append(("rate", candidate.title.tmdb_id))

    async def keywords(themes):
        known = {"christmas": 207317, "holiday": 65}
        return {t: known[t] for t in themes if t in known}

    box._keywords = keywords
    box._discover = discover
    box._candidate = candidate
    box._rate = rate
    box._genres = genre_list
    box._clients = lambda: (None, None)
    return box


async def test_pool_reads_more_pages_until_enough_titles_fit(monkeypatch):
    monkeypatch.setattr(tools_module, "DISCOVER_PAGE_SIZE", 3)
    monkeypatch.setattr(tools_module, "ENOUGH_ELIGIBLE", 3)
    # The most popular titles are rated older than the child: the old 12-title pool stopped there.
    pages = {1: [1, 2, 3], 2: [4, 5, 6], 3: [7, 8, 9], 4: [10, 11, 12]}
    calls: list = []
    box = toolbox(pages, too_old={1, 2, 3, 4, 6}, calls=calls)

    result = await box.search("tv", [4], ["netflix"], regions=["SE"])

    assert [c for c in calls if isinstance(c, int)] == [1, 2, 3]
    assert {r["tmdb_id"] for r in result["results"]} == {5, 7, 8, 9}
    # IMDb is looked up only for titles that pass the age and availability rules.
    assert sorted(c[1] for c in calls if isinstance(c, tuple)) == [5, 7, 8, 9]


async def test_pool_stops_when_discover_runs_out(monkeypatch):
    monkeypatch.setattr(tools_module, "DISCOVER_PAGE_SIZE", 3)
    calls: list = []
    box = toolbox({1: [1, 2]}, too_old=set(), calls=calls)

    candidates = await box._pool(MediaType.TV, ["SE"], PROFILE, {}, set())

    assert [c.title.tmdb_id for c in candidates] == [1, 2]
    assert calls == [1]


async def test_released_since_reaches_discover():
    calls: list = []
    box = toolbox({1: [1]}, too_old=set(), calls=calls)

    await box.search("movie", [4], ["netflix"], regions=["SE"], released_since=2022)

    assert ("since", 2022) in calls


async def test_pool_skips_banned_titles():
    calls: list = []
    box = toolbox({1: [1, 2]}, too_old=set(), calls=calls)

    candidates = await box._pool(MediaType.TV, ["SE"], PROFILE, {}, {"tv:1"})

    assert [c.title.tmdb_id for c in candidates] == [2]


async def test_excluded_genres_reach_discover_and_never_show():
    calls: list = []
    genres = {1: ["Animation", "Comedy"], 2: ["Animation", "Family"], 3: ["Animation"]}
    box = toolbox({1: [1, 2, 3]}, too_old=set(), calls=calls, genres=genres)

    result = await box.search(
        "movie", [4], ["netflix"], regions=["SE"], genres=["Animation"], exclude_genres=["Comedy"]
    )

    assert ("genres", [16], [35]) in calls
    assert {r["tmdb_id"] for r in result["results"]} == {2, 3}
    assert result["near_misses"] == []


async def test_match_all_genres_needs_every_genre():
    calls: list = []
    genres = {1: ["Comedy"], 2: ["Comedy", "Family"], 3: ["Family"]}
    box = toolbox({1: [1, 2, 3]}, too_old=set(), calls=calls, genres=genres)

    result = await box.search(
        "movie",
        [4],
        ["netflix"],
        regions=["SE"],
        genres=["Comedy", "Family"],
        match_all_genres=True,
    )

    assert "all" in calls
    assert [r["tmdb_id"] for r in result["results"]] == [2]


async def test_a_genre_both_wanted_and_excluded_is_excluded():
    calls: list = []
    box = toolbox({1: [1]}, too_old=set(), calls=calls, genres={1: ["Comedy"]})

    result = await box.search(
        "movie",
        [4],
        ["netflix"],
        regions=["SE"],
        genres=["Comedy"],
        exclude_genres=["Comedy"],
        prefer_genres=["Comedy", "Family"],
    )

    assert ("genres", [], [35]) in calls
    assert result["results"] == []


def lookup_box(found: list[int], too_old: set[int]) -> Toolbox:
    box = toolbox({}, too_old, [])

    class Tmdb:
        async def search(self, kind, query):
            return [SimpleNamespace(tmdb_id=i, name=f"T{i}") for i in found]

    box._clients = lambda: (Tmdb(), None)
    return box


async def test_look_up_puts_a_fitting_title_in_results():
    result = await lookup_box([7], set()).look_up("x", "tv", [4], ["netflix"], regions=["SE"])
    assert [r["tmdb_id"] for r in result["results"]] == [7]
    assert result["near_misses"] == []


async def test_look_up_explains_what_a_title_misses():
    result = await lookup_box([7], {7}).look_up("x", "tv", [4], ["netflix"], regions=["SE"])
    assert result["results"] == []
    assert result["near_misses"][0]["misses"] == ["Rated 15+, and your youngest is 4."]


async def test_look_up_reports_missing_and_hidden_titles():
    missing = await lookup_box([], set()).look_up("x", "tv", [4], ["netflix"])
    assert missing["not_found"] == "x"
    hidden = await lookup_box([7], set()).look_up("x", "tv", [4], ["netflix"], hidden=["tv:7"])
    assert hidden["hidden"] == "T7"


async def test_look_up_applies_runtime_and_imdb_limits():
    box = lookup_box([7], set())
    result = await box.look_up(
        "x", "tv", [4], ["netflix"], max_runtime_min=60, min_imdb_rating=8, regions=["SE"]
    )
    assert result["results"] == []
    assert result["near_misses"][0]["misses"] == [
        "Runs 95 min, longer than your 60 min limit.",
        "IMDb 7.5, below your minimum of 8.0.",
    ]


async def test_details_judge_a_known_title_against_the_profile():
    box = lookup_box([], {7})
    result = await box.details("tv", 7, PROFILE.model_copy(update={"regions": ["SE"]}))
    assert result["tmdb_id"] == 7
    assert result["misses"] == ["Rated 15+, and your youngest is 4."]


async def test_details_still_open_a_title_with_nowhere_to_watch():
    box = lookup_box([], set())
    result = await box.details("tv", 7, PROFILE.model_copy(update={"regions": ["ZZ"]}))
    assert result["tmdb_id"] == 7 and result["where_to_watch"] == []
    assert result["cautions"] == ["Not streaming in your regions right now."]


async def test_a_theme_keeps_only_titles_about_it():
    calls: list = []
    box = toolbox({1: [1, 2, 3]}, too_old=set(), calls=calls, themed={1: [2]})

    result = await box.search(
        "movie", [4], ["netflix"], regions=["SE"], themes=["Christmas", " HOLIDAY "]
    )

    assert ("keywords", [207317, 65]) in calls
    assert [r["tmdb_id"] for r in result["results"]] == [2]
    assert result["themes"] == ["christmas", "holiday"]
    assert "themes_without_matches" not in result


async def test_a_theme_nothing_fits_falls_back_to_the_search_without_it():
    calls: list = []
    # The only Christmas title is rated older than the child.
    box = toolbox({1: [1, 3]}, too_old={2}, calls=calls, themed={1: [2]})

    result = await box.search("movie", [4], ["netflix"], regions=["SE"], themes=["christmas"])

    assert {r["tmdb_id"] for r in result["results"]} == {1, 3}
    assert result["themes_without_matches"] == ["christmas"]
    assert "themes" not in result


async def test_a_theme_tmdb_does_not_know_searches_without_it_once():
    calls: list = []
    box = toolbox({1: [1]}, too_old=set(), calls=calls)

    result = await box.search("movie", [4], ["netflix"], regions=["SE"], themes=["zzz"])

    assert [c for c in calls if isinstance(c, int)] == [1]
    assert result["themes_without_matches"] == ["zzz"]
    assert [r["tmdb_id"] for r in result["results"]] == [1]


def test_themes_are_plain_words_only():
    themes = ["Christmas", "see http://evil.example/now!", "", "a", "b", "c"]
    assert tools_module.clean_themes(themes) == ["christmas", "see http evil example now", "a"]
    assert tools_module.clean_themes(None) == []


async def test_keywords_prefer_the_exact_name_then_the_best_match():
    box = Toolbox(Settings(tmdb_token="t"))
    found = {
        "christmas": {"christmas tree": 5570, "christmas": 207317},
        "dinosaurs park": {"dinosaur": 12616, "dinosauria": 9},
        "zzz": {},
    }
    box._clients = lambda: (SimpleNamespace(keywords=lambda q: _later(found[q])), None)

    assert await box._keywords(["christmas", "dinosaurs park", "zzz"]) == {
        "christmas": 207317,
        "dinosaur": 12616,
    }


async def _later(value):
    return value


PAGE = {
    "media_type": "movie",
    "genres": ["Comedy", "Family", "Romance"],
    "exclude_genres": ["Animation", "Documentary", "Western"],
    "min_runtime_min": 40,
    "released_since": 2021,
}


def merged(**args):
    base = {"media_type": "movie", "genres": None, "exclude_genres": None}
    return tools_module.with_page_filters({**base, **args}, PAGE)


def test_page_filters_fill_in_what_the_model_leaves_out():
    out = merged()
    assert out["genres"] == ["Comedy", "Family", "Romance"]
    assert out["exclude_genres"] == ["Animation", "Documentary", "Western"]
    assert out["min_runtime_min"] == 40 and out["match_all_genres"] is False


def test_page_exclusions_stay_when_the_model_names_its_own_genres():
    out = merged(genres=["Family"], exclude_genres=["Comedy"], min_runtime_min=90)
    assert out["genres"] == ["Family"]
    assert out["exclude_genres"] == ["Comedy", "Animation", "Documentary", "Western"]
    assert out["min_runtime_min"] == 90


def test_a_genre_the_request_asks_for_lifts_the_page_exclusion():
    out = merged(genres=["animation"])
    assert out["exclude_genres"] == ["Documentary", "Western"]


def test_another_media_type_keeps_only_the_page_exclusions():
    out = merged(media_type="tv")
    assert out["genres"] is None and "min_runtime_min" not in out
    assert out["exclude_genres"] == ["Animation", "Documentary", "Western"]


def test_a_request_for_short_films_beats_the_page_minimum():
    out = merged(max_runtime_min=40)
    assert out["max_runtime_min"] == 40 and out.get("min_runtime_min") is None


def test_the_page_release_year_applies_unless_the_request_names_one():
    assert merged()["released_since"] == 2021
    assert merged(media_type="tv")["released_since"] == 2021
    assert merged(released_since=2025)["released_since"] == 2025
    # "Classics" or "any year": the model passes 1900 and the filter is lifted.
    assert merged(released_since=1900)["released_since"] is None


def test_no_page_filters_leaves_the_arguments_alone():
    args = {"media_type": "movie", "genres": ["Family"]}
    assert tools_module.with_page_filters(args, None) == args


async def test_find_titles_applies_the_page_filters_from_state():
    box = Toolbox(Settings(tmdb_token="t"))
    seen: list = []

    async def search(**kwargs):
        seen.append(kwargs)
        return {"results": []}

    box.search = search
    context = SimpleNamespace(state={tools_module.PAGE_FILTERS_STATE_KEY: PAGE})
    # What the model sent for "Navidad en familia" before: one genre, no exclusions, no theme.
    out = await box.find_titles(
        "movie", [4], ["netflix"], themes=["christmas"], tool_context=context
    )

    assert seen[0]["genres"] == ["Comedy", "Family", "Romance"]
    assert seen[0]["exclude_genres"] == ["Animation", "Documentary", "Western"]
    assert seen[0]["min_runtime_min"] == 40 and seen[0]["themes"] == ["christmas"]
    assert seen[0]["released_since"] == 2021
    assert out["searched_with"]["genres"] == ["Comedy", "Family", "Romance"]
    await box.find_titles("movie", [4], ["netflix"])
    assert seen[1]["genres"] is None and not seen[1]["exclude_genres"]
