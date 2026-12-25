import asyncio

import httpx
import pytest
import respx

from nido.config import Settings
from nido.languages import Languages
from nido.sources.streaming import (
    DIRECT_URL,
    RAPIDAPI_URL,
    StreamingClient,
    StreamingUnavailable,
    parse_languages,
)
from nido.store import MemoryStore

SHOW = {
    "streamingOptions": {
        "se": [
            {
                "service": {"id": "netflix", "name": "Netflix"},
                "type": "subscription",
                "audios": [{"language": "eng"}, {"language": "swe"}],
                "subtitles": [
                    {"closedCaptions": False, "locale": {"language": "swe"}},
                    {"closedCaptions": True, "locale": {"language": "eng"}},
                ],
            },
            {
                "service": {"id": "netflix", "name": "Netflix"},
                "type": "subscription",
                "quality": "uhd",
                "audios": [{"language": "spa", "region": "419"}, {"language": "eng"}],
                "subtitles": [{"closedCaptions": False, "locale": {"language": "spa"}}],
            },
            {
                "service": {"id": "prime", "name": "Prime Video"},
                "type": "addon",
                "audios": [{"language": "fra"}],
                "subtitles": [],
            },
            {
                "service": {"id": "prime", "name": "Prime Video"},
                "type": "subscription",
                "audios": [{"language": "nob"}, {"language": "eng"}],
                "subtitles": [],
            },
            {
                "service": {"id": "viaplay", "name": "Viaplay"},
                "type": "rent",
                "audios": [{"language": "swe"}],
                "subtitles": [],
            },
        ],
        "no": [{"service": {"id": "hbo", "name": "Max"}, "audios": [{"language": "nor"}]}],
    }
}


def test_languages_merge_every_option_of_a_service():
    services = parse_languages(SHOW, "SE")
    assert services == [
        {
            "service": "netflix",
            "name": "Netflix",
            "access": ["subscription"],
            "audios": ["eng", "swe", "spa-419"],
            "subtitles": ["swe", "eng", "spa"],
            "closed_captions": ["eng"],
        },
        {
            "service": "prime_video",
            "name": "Prime Video",
            "access": ["addon", "subscription"],
            # The add-on's French is not what the subscription plays; nob is shown as nor.
            "audios": ["nor", "eng"],
            "subtitles": [],
            "closed_captions": [],
        },
        {
            "service": None,
            "name": "Viaplay",
            "access": ["rent"],
            "audios": ["swe"],
            "subtitles": [],
            "closed_captions": [],
        },
    ]
    # Nido's own service names, whatever the API calls them.
    assert parse_languages(SHOW, "no")[0]["name"] == "HBO Max"
    assert parse_languages(SHOW, "dk") == []


@pytest.mark.parametrize(
    ("key", "base", "header"),
    [("motn-key-abc", DIRECT_URL, "X-API-Key"), ("rapid123", RAPIDAPI_URL, "X-RapidAPI-Key")],
)
@respx.mock
def test_the_key_picks_the_host(key, base, header):
    route = respx.get(f"{base}/shows/tv/7").mock(return_value=httpx.Response(200, json=SHOW))
    found = asyncio.run(StreamingClient(key).languages("tv", 7, "SE"))
    assert found[0]["service"] == "netflix"
    request = route.calls.last.request
    assert request.headers[header] == key and request.url.params["country"] == "se"


@respx.mock
def test_unknown_title_is_empty_and_errors_never_carry_the_key():
    respx.get(f"{DIRECT_URL}/shows/movie/1").mock(return_value=httpx.Response(404))
    respx.get(f"{DIRECT_URL}/shows/movie/2").mock(return_value=httpx.Response(429))
    client = StreamingClient("motn-key-secret")
    assert asyncio.run(client.languages("movie", 1, "SE")) == []
    with pytest.raises(StreamingUnavailable) as exc:
        asyncio.run(client.languages("movie", 2, "SE"))
    assert "secret" not in str(exc.value)


def test_lookups_are_cached_for_everyone_and_misses_spend_the_budgets():
    calls: list[tuple[str, int, str]] = []

    async def fetch(media_type: str, tmdb_id: int, region: str):
        calls.append((media_type, tmdb_id, region))
        if tmdb_id == 9:
            raise StreamingUnavailable("HTTP 500")
        return parse_languages(SHOW, region)

    settings = Settings(store="memory", auth="none", max_language_lookups_per_day=2)
    languages = Languages(settings, MemoryStore(), fetch=fetch)
    first = asyncio.run(languages.lookup("movie", 1, ["se"]))
    assert first["regions"][0]["region"] == "SE"
    assert first["regions"][0]["services"][0]["audios"] == ["eng", "swe", "spa-419"]
    # Cached: the same title costs nothing again.
    asyncio.run(languages.lookup("movie", 1, ["SE"]))
    assert calls == [("movie", 1, "SE")]
    failed = asyncio.run(languages.lookup("movie", 9, ["SE"]))
    assert failed["regions"][0]["status"] == "unavailable"
    over = asyncio.run(languages.lookup("movie", 2, ["SE"]))
    assert over["regions"][0]["status"] == "over_limit" and len(calls) == 2

    async def family_spent() -> bool:
        return False

    fresh = Languages(Settings(store="memory", auth="none"), MemoryStore(), fetch=fetch)
    blocked = asyncio.run(fresh.lookup("movie", 3, ["SE"], family_spent))
    assert blocked["regions"][0]["status"] == "over_limit" and len(calls) == 2
