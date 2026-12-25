"""Audio and subtitle languages per service, for a title's Details tab.

Answers come from the Streaming Availability API and are cached for every family alike, so a
title opened once costs nothing the next time anyone opens it. Misses spend one shared daily
budget (`max_language_lookups_per_day`) that keeps Nido inside the API's free plan.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from nido.config import Settings
from nido.sources.streaming import StreamingClient, StreamingUnavailable
from nido.store import Store

log = logging.getLogger(__name__)

LANGUAGES_TTL = timedelta(days=14)
# The shared budget lives in the usage counters under this id, which is no family's.
GLOBAL_BUDGET = "_streaming_availability"


class LanguagesOver(Exception):
    """Today's shared budget of uncached lookups is spent."""


Fetch = Callable[[str, int, str], Awaitable[list[dict[str, Any]]]]
# Counts one uncached lookup for the asking family; False when its own share is spent.
Spend = Callable[[], Awaitable[bool]]


async def _free() -> bool:
    return True


class Languages:
    def __init__(self, settings: Settings, store: Store, fetch: Fetch | None = None) -> None:
        self._settings = settings
        self._store = store
        self._fetch = fetch
        if fetch is None and settings.streaming_key:
            self._fetch = StreamingClient(
                settings.streaming_key, timeout_s=settings.http_timeout_s
            ).languages

    @property
    def enabled(self) -> bool:
        return self._fetch is not None

    async def for_region(
        self, media_type: str, tmdb_id: int, region: str, spend: Spend = _free
    ) -> dict[str, Any]:
        """{"region", "services", "retrieved_at"}; raises LanguagesOver or StreamingUnavailable."""
        assert self._fetch is not None
        region = region.upper()
        key = f"sa:languages:v1:{media_type}:{tmdb_id}:{region}"
        hit = await self._store.cache_get(key, LANGUAGES_TTL)
        if hit is not None:
            return {
                "region": region,
                "services": hit.data.get("services", []),
                "retrieved_at": hit.retrieved_at.isoformat(),
            }
        if not await spend():
            raise LanguagesOver
        spent = await self._store.take_quota(
            GLOBAL_BUDGET,
            "languages",
            datetime.now(UTC).date(),
            self._settings.max_language_lookups_per_day,
        )
        if spent is None:
            raise LanguagesOver
        services = await self._fetch(media_type, tmdb_id, region)
        # A title the API lacks is cached too, so it does not spend a call every time.
        at = await self._store.cache_put(key, {"services": services}, LANGUAGES_TTL)
        return {"region": region, "services": services, "retrieved_at": at.isoformat()}

    async def lookup(
        self, media_type: str, tmdb_id: int, regions: list[str], spend: Spend = _free
    ) -> dict[str, Any]:
        """Every region the family watches in; a region that could not be read says why."""
        found: list[dict[str, Any]] = []
        for region in regions:
            try:
                found.append(await self.for_region(media_type, tmdb_id, region, spend))
            except LanguagesOver:
                found.append({"region": region.upper(), "services": [], "status": "over_limit"})
            except StreamingUnavailable as exc:
                log.warning("streaming availability failed: %s", exc)
                found.append({"region": region.upper(), "services": [], "status": "unavailable"})
        return {"enabled": True, "regions": found}


__all__ = ["GLOBAL_BUDGET", "LANGUAGES_TTL", "Languages", "LanguagesOver"]
