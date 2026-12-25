"""Streaming Availability API (Movie of the Night): audio and subtitle languages per service.

TMDB says where a title streams but not in which languages. This API does, per country and
service (https://docs.movieofthenight.com). Its free plan is small, so callers cache every answer
and spend a shared daily budget on misses only.
"""

from __future__ import annotations

from typing import Any

import httpx

from nido.catalog import SERVICES_BY_KEY

DIRECT_URL = "https://api.movieofthenight.com/v4"
RAPIDAPI_URL = "https://streaming-availability.p.rapidapi.com"
RAPIDAPI_HOST = "streaming-availability.p.rapidapi.com"
SOURCE = "Streaming Availability API"

# The API's service ids for the services Nido knows; the rest keep the API's own name.
SERVICE_KEYS = {
    "netflix": "netflix",
    "disney": "disney_plus",
    "prime": "prime_video",
    "hbo": "hbo_max",
    "max": "hbo_max",
    "apple": "apple_tv_plus",
}


class StreamingUnavailable(Exception):
    """The API did not answer or refused (bad key, plan limit). Says why in a few words and never
    carries the request, whose headers hold the key."""


class StreamingClient:
    def __init__(
        self, api_key: str, *, timeout_s: float = 20.0, http: httpx.AsyncClient | None = None
    ) -> None:
        # Keys made on Movie of the Night's own site start "motn-key-"; others are RapidAPI keys.
        if api_key.startswith("motn-key-"):
            self._base = DIRECT_URL
            headers = {"X-API-Key": api_key}
        else:
            self._base = RAPIDAPI_URL
            headers = {"X-RapidAPI-Key": api_key, "X-RapidAPI-Host": RAPIDAPI_HOST}
        self._http = http or httpx.AsyncClient(timeout=timeout_s)
        self._headers = headers

    async def aclose(self) -> None:
        await self._http.aclose()

    async def languages(self, media_type: str, tmdb_id: int, country: str) -> list[dict[str, Any]]:
        """Audio and subtitle languages per service in `country`; [] for a title it lacks."""
        kind = "movie" if media_type == "movie" else "tv"
        try:
            response = await self._http.get(
                f"{self._base}/shows/{kind}/{tmdb_id}",
                params={"country": country.lower()},
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            raise StreamingUnavailable(type(exc).__name__) from None
        if response.status_code == 404:
            return []
        if response.status_code != 200:
            raise StreamingUnavailable(f"HTTP {response.status_code}")
        return parse_languages(response.json(), country)


# Two codes for one language in the API's answers; Nido shows one name.
SAME_LANGUAGE = {"nob": "nor"}

# What a family's own subscription plays: its languages win over an add-on, rental or purchase,
# which can carry other ones.
INCLUDED = ("subscription", "free")


def _locale(item: dict[str, Any]) -> str | None:
    language = str(item.get("language") or "").strip().lower()
    if not language:
        return None
    language = SAME_LANGUAGE.get(language, language)
    region = str(item.get("region") or "").strip().upper()
    return f"{language}-{region}" if region else language


def _add(found: list[str], code: str | None) -> None:
    if code and code not in found:
        found.append(code)


def parse_languages(show: dict[str, Any], country: str) -> list[dict[str, Any]]:
    """One entry per service, in the API's order, with its options' languages merged.

    A service lists one option per way to watch (subscription, add-on, rent, buy, HD, 4K). When
    it is included in a subscription or free, only those options count; otherwise all of them,
    in first-seen order.
    """
    options = (show.get("streamingOptions") or {}).get(country.lower()) or []
    by_service: dict[str, list[dict[str, Any]]] = {}
    for option in options:
        service_id = str((option.get("service") or {}).get("id") or "").strip().lower()
        if service_id:
            by_service.setdefault(service_id, []).append(option)
    services: list[dict[str, Any]] = []
    for service_id, all_options in by_service.items():
        info = all_options[0].get("service") or {}
        key = SERVICE_KEYS.get(service_id)
        access: list[str] = []
        for option in all_options:
            _add(access, str(option.get("type") or "") or None)
        included = [o for o in all_options if o.get("type") in INCLUDED]
        audios: list[str] = []
        subtitles: list[str] = []
        captions: list[str] = []
        for option in included or all_options:
            for audio in option.get("audios") or []:
                _add(audios, _locale(audio))
            for subtitle in option.get("subtitles") or []:
                code = _locale(subtitle.get("locale") or {})
                _add(subtitles, code)
                if subtitle.get("closedCaptions"):
                    _add(captions, code)
        services.append(
            {
                "service": key,
                "name": SERVICES_BY_KEY[key].name if key else str(info.get("name") or service_id),
                "access": access,
                "audios": audios,
                "subtitles": subtitles,
                "closed_captions": captions,
            }
        )
    return services


__all__ = ["SOURCE", "StreamingClient", "StreamingUnavailable", "parse_languages"]
