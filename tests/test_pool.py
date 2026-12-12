from types import SimpleNamespace

from nido.agent import tools as tools_module
from nido.agent.tools import Toolbox
from nido.config import Settings
from nido.models import FamilyProfile, MediaType, Title, TitleText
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
        async def search(self, kind, query, locale="en"):
            if kind is not MediaType.TV:
                return []
            return [SimpleNamespace(tmdb_id=i, name=f"T{i}") for i in found]

    box._clients = lambda: (Tmdb(), None)
    return box


async def test_look_up_puts_a_fitting_title_in_results():
    result = await lookup_box([7], set()).look_up("x", [4], ["netflix"], regions=["SE"])
    assert [r["tmdb_id"] for r in result["results"]] == [7]
    assert result["near_misses"] == []


async def test_look_up_explains_what_a_title_misses():
    result = await lookup_box([7], {7}).look_up("x", [4], ["netflix"], regions=["SE"])
    assert result["results"] == [] and result["near_misses"] == []
    # The fake search names it "T7" and the question was "x": not a match by name, so not kept.
    assert result["name_misses"] == []


async def test_look_up_reports_missing_and_hidden_titles():
    missing = await lookup_box([], set()).look_up("x", [4], ["netflix"])
    assert missing["not_found"] == "x"
    hidden = await lookup_box([7], set()).look_up("x", [4], ["netflix"], hidden=["tv:7"])
    assert hidden["hidden"] == "T7"


async def test_look_up_applies_runtime_and_imdb_limits():
    box = named_box({7: "Ivy"}, {}, set())

    async def rate(candidate):
        candidate.rating = make(7).rating

    box._rate = rate
    result = await box.look_up(
        "ivy", [4], ["netflix"], max_runtime_min=60, min_imdb_rating=8, regions=["SE"]
    )
    assert result["results"] == []
    assert result["name_misses"][0]["misses"] == [
        "Runs 95 min, longer than your 60 min limit.",
        "IMDb 7.5, below your minimum of 8.0.",
    ]


def named_box(movies: dict[int, str], series: dict[int, str], too_old: set[int]) -> Toolbox:
    """A toolbox whose name search finds `movies` and `series` (id -> name)."""
    box = toolbox({}, too_old, [])
    names = {**movies, **series}

    class Tmdb:
        async def search(self, kind, query, locale="en"):
            found = movies if kind is MediaType.MOVIE else series
            return [SimpleNamespace(tmdb_id=i, name=n) for i, n in found.items()]

    async def candidate(kind, tmdb_id, regions):
        c = make(tmdb_id, min_age=15 if tmdb_id in too_old else 0)
        c.title = Title(
            media_type=kind,
            tmdb_id=tmdb_id,
            name=names[tmdb_id],
            runtime_min=95,
            translations={"es": TitleText(name=ES_NAMES.get(tmdb_id, ""))},
        )
        return c

    box._clients = lambda: (Tmdb(), None)
    box._candidate = candidate
    return box


ES_NAMES = {1: "Eva y Beba: Destinadas a la danza", 2: "Eva y Beba"}


async def test_look_up_finds_a_movie_and_a_series_without_being_told_which():
    box = named_box({2: "Ivy + Bean"}, {9: "Ivy and Bean Show"}, set())
    result = await box.look_up("ivy", [4], ["netflix"], regions=["SE"])
    assert [(r["media_type"], r["tmdb_id"]) for r in result["results"]] == [("movie", 2), ("tv", 9)]


async def test_look_up_puts_the_closest_name_first_in_any_language():
    box = named_box({1: "Ivy + Bean: Doomed to Dance", 2: "Ivy + Bean", 3: "Evangeline"}, {}, set())
    result = await box.look_up("eva y beba", [4], ["netflix"], regions=["SE"], locale="es")
    assert [r["tmdb_id"] for r in result["results"]] == [2, 1, 3]
    assert result["results"][0]["title"] == "Eva y Beba"


async def test_look_up_named_only_keeps_titles_with_every_word_asked():
    box = named_box({1: "Ivy + Bean: Doomed to Dance", 2: "Ivy + Bean", 3: "Evangeline"}, {}, set())
    result = await box.look_up("beba", [4], ["netflix"], regions=["SE"], named_only=True)
    assert [r["tmdb_id"] for r in result["results"]] == [1, 2]
    nothing = await box.look_up("something funny", [4], ["netflix"], named_only=True)
    assert nothing["results"] == [] and nothing["near_misses"] == []


async def test_look_up_folds_away_the_matches_that_do_not_fit():
    # "Ivy" is rated older, "Ivy + Bean" fits, "Ivy League" is a series on a page set to movies.
    box = named_box({1: "Ivy", 2: "Ivy + Bean"}, {3: "Ivy League"}, {1})
    result = await box.look_up("ivy", [4], ["netflix"], regions=["SE"], page_media_type="movie")
    assert [r["tmdb_id"] for r in result["results"]] == [2]
    # The one that only is the other kind comes before the one rated older.
    assert [(r["tmdb_id"], r["misses"]) for r in result["name_misses"]] == [
        (3, ["It is a series, and your filters are set to movies."]),
        (1, ["Rated 15+, and your youngest is 4."]),
    ]
    assert result["near_misses"] == []


async def test_look_up_folds_away_a_title_no_country_has_rated():
    box = named_box({1: "Ivy"}, {}, set())
    candidate = box._candidate

    async def unrated(kind, tmdb_id, regions):
        c = await candidate(kind, tmdb_id, regions)
        c.classifications = []
        return c

    box._candidate = unrated
    result = await box.look_up("ivy", [4], ["netflix"], regions=["SE"])
    assert result["results"] == []
    card = result["name_misses"][0]
    assert card["misses"] == ["No official age rating found in any reference country."]
    assert card["misses"][0] not in card["cautions"]


async def test_look_up_keeps_at_most_five_matches_that_do_not_fit():
    movies = {i: f"Ivy {i}" for i in range(1, 9)}
    result = await named_box(movies, {}, set(movies)).look_up("ivy", [4], ["netflix"])
    assert [r["tmdb_id"] for r in result["name_misses"]] == [1, 2, 3, 4, 5]


async def test_look_up_skips_a_hidden_match_and_keeps_the_others():
    box = named_box({1: "Ivy", 2: "Ivy + Bean"}, {}, set())
    result = await box.look_up("ivy", [4], ["netflix"], regions=["SE"], hidden=["movie:1"])
    assert [r["tmdb_id"] for r in result["results"]] == [2]
    assert result["hidden"] == "Ivy"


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


def related_box(
    ids: dict[str, list[int]],
    too_old: set[int] = frozenset(),
    unrated: set[int] = frozenset(),
    nowhere: set[int] = frozenset(),
) -> Toolbox:
    """A toolbox whose Similar and Collection lists are `ids`; titles in `too_old` are rated
    15+, those in `unrated` have no rating and those in `nowhere` no offer in the region."""
    box = Toolbox(Settings(tmdb_token="t"))

    async def related_ids(kind, media, tmdb_id):
        meta = {"name": "Sample Collection", "names": {"es": "Colección de ejemplo"}}
        return ids.get(kind, []), meta if kind == "collection" else {}

    async def candidate(kind, tmdb_id, regions):
        if tmdb_id == 404:
            raise RuntimeError("gone")
        c = make(
            tmdb_id,
            min_age=15 if tmdb_id in too_old else 0,
            cert=None if tmdb_id in unrated else "Btl",
        )
        if tmdb_id in nowhere:
            c.availability = []
        return c

    box._related_ids = related_ids
    box._candidate = candidate
    return box


async def test_similar_titles_keep_only_rated_watchable_titles_the_family_did_not_hide():
    box = related_box({"similar": [1, 2, 3, 4, 5, 404]}, too_old={2}, unrated={3}, nowhere={4})
    out = await box.related("similar", "movie", 10, PROFILE, hidden=["movie:5"])
    assert [i["tmdb_id"] for i in out["items"]] == [1]
    assert out["items"][0]["fit"] == "ok" and out["name"] is None


async def test_a_collection_shows_every_part_in_order_and_says_which_do_not_fit():
    box = related_box({"collection": [1, 2, 3, 4, 5]}, too_old={2}, unrated={3}, nowhere={4})
    out = await box.related("collection", "movie", 1, PROFILE, hidden=["movie:5"], locale="es")
    assert [(i["tmdb_id"], i["fit"]) for i in out["items"]] == [
        (1, "ok"),
        (2, "age"),
        (3, "ok"),
        (4, "unavailable"),
        (5, "hidden"),
    ]
    assert out["items"][0]["current"] and out["items"][1]["age"] == 15
    assert out["name"] == "Colección de ejemplo"


async def test_related_lists_ignore_the_search_limits_but_never_the_age():
    strict = PROFILE.model_copy(update={"max_runtime_min": 30, "min_imdb_rating": 9.5})
    out = await related_box({"similar": [1, 2]}, too_old={2}).related(
        "similar", "movie", 10, strict
    )
    assert [i["tmdb_id"] for i in out["items"]] == [1]


async def test_only_titles_on_a_loaded_list_count_as_related():
    from nido.store import MemoryStore

    store = MemoryStore()
    box = Toolbox(Settings(tmdb_token="t"), cache=store)

    class Tmdb:
        async def related_ids(self, media_type, tmdb_id):
            return {"ids": [5, 6]}

        async def details(self, media_type, tmdb_id):
            return {"id": tmdb_id, "title": "X", "belongs_to_collection": {"id": 9}}

        async def collection(self, collection_id):
            return {"name": "Sample Collection", "names": {}, "ids": [1, 2]}

    box._tmdb = Tmdb()
    assert not await box.is_related("movie", 1, "movie:5")  # nothing loaded yet
    await box._related_ids("similar", MediaType.MOVIE, 1)
    assert await box.is_related("movie", 1, "movie:5")
    assert not await box.is_related("movie", 1, "movie:2")
    await box._related_ids("collection", MediaType.MOVIE, 1)
    assert await box.is_related("movie", 1, "movie:2")
    assert not await box.is_related("movie", 1, "tv:5")
    assert not await box.is_related("movie", 1, "movie:77")
