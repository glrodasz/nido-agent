from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx

from nido.models import MediaType, TitleRef
from nido.sources.omdb import BASE_URL, OmdbClient, OmdbUnavailable, parse_rating

REF = TitleRef(media_type=MediaType.MOVIE, tmdb_id=1)
NOW = datetime(2026, 10, 25, tzinfo=UTC)


def test_parse_rating_with_votes():
    rating = parse_rating(
        REF, "tt1", {"Response": "True", "imdbRating": "7.8", "imdbVotes": "123,456"}, now=NOW
    )
    assert (rating.score, rating.votes, rating.source) == (7.8, 123456, "IMDb (via OMDb)")
    assert str(rating.source_url) == "https://www.imdb.com/title/tt1/"


def test_missing_rating_is_none_never_a_guess():
    assert parse_rating(REF, "tt1", {"Response": "True", "imdbRating": "N/A"}) is None
    assert parse_rating(REF, "tt1", {"Response": "False", "Error": "Not found"}) is None


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(401, json={"Response": "False", "Error": "Request limit reached!"}),
        httpx.Response(200, json={"Response": "False", "Error": "Request limit reached!"}),
        httpx.Response(503),
        httpx.ConnectTimeout("slow"),
    ],
)
@respx.mock
async def test_a_refusal_is_not_a_missing_rating_and_never_names_the_key(answer):
    route = respx.get(BASE_URL)
    route.mock(side_effect=answer) if isinstance(answer, Exception) else route.mock(
        return_value=answer
    )
    client = OmdbClient("sample-key")
    with pytest.raises(OmdbUnavailable) as failed:
        await client.imdb_rating(REF, "tt1")
    assert "sample-key" not in f"{failed.value!s} {failed.value!r}"
    assert failed.value.__cause__ is None  # the httpx error carries the URL, and so the key


@respx.mock
async def test_a_title_omdb_does_not_know_has_no_rating():
    respx.get(BASE_URL).mock(
        return_value=httpx.Response(200, json={"Response": "False", "Error": "Incorrect IMDb ID."})
    )
    assert await OmdbClient("sample-key").imdb_rating(REF, "tt1") is None


async def test_a_search_goes_on_without_imdb_scores_when_omdb_refuses(caplog):
    from nido.agent.tools import Toolbox
    from nido.config import Settings
    from nido.store import MemoryStore

    store = MemoryStore()
    toolbox = Toolbox(Settings(tmdb_token="t", omdb_key="sample-key"), cache=store)
    asked = []

    class Omdb:
        async def imdb_rating(self, ref, imdb_id):
            asked.append(imdb_id)
            raise OmdbUnavailable("HTTP 401")

    toolbox._tmdb, toolbox._omdb = object(), Omdb()
    assert await toolbox._imdb_rating(REF, "tt1") is None
    assert await toolbox._imdb_rating(REF, "tt2") is None
    assert asked == ["tt1"]  # one refusal pauses OMDb: the other titles do not ask again
    # Nothing was saved as "no rating": the score comes back once OMDb answers.
    assert await store.cache_get("omdb:tt1", timedelta(days=1)) is None
    assert "sample-key" not in caplog.text
