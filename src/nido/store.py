"""Persistence: family profiles, watchlists and the external API response cache.

Two implementations behind one interface: `MemoryStore` for tests and local runs, and
`FirestoreStore` for Cloud Run. Firestore layout:

    families/{uid}                    the family profile (FamilyProfile fields + updated_at)
    families/{uid}/watchlist/{key}    one WatchlistItem per saved title (key: "movie:123")
    families/{uid}/titles/{key}       one TitleMark per marked title: seen, liked, rewatch, banned
    families/{uid}/age_estimates/{key} one EstimatedTitle per title Nido gave an AI age estimate
                                      in the family's searches
    members/{uid}                     one Member per account: which family it belongs to
    invites/{token}                   one Invite per invite link (single use, expires)
    usage/{family}_{day}              {<kind>: count, expire_at}: requests a family made that UTC
                                      day, for the daily quotas; TTL on expire_at cleans them up.
                                      The family ALL_FAMILIES holds the counts shared by all
    ask_logs/{id}                     one Ask Nido question with its answer, for the Quality page
                                      (nido.asklog); TTL on expire_at deletes it after 30 days

A family's id is its owner's uid; the parameters below named `uid` are family ids.
    cache/{key}                       {payload (JSON), retrieved_at, expire_at}; a TTL policy
                                      on expire_at deletes stale entries (infra/bootstrap.sh)

Cache entries keep their retrieval time so a cached rating or offer still reports when it was
actually fetched, never when it was served.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

from nido.models import (
    EstimatedTitle,
    FamilyProfile,
    Invite,
    Member,
    TitleMark,
    WatchlistItem,
)

# Counts the requests of every family together, for the global daily caps. Never a real family: a
# family id is a Firebase uid, which has no hyphen for Google accounts.
ALL_FAMILIES = "all-families"


@dataclass(frozen=True)
class Cached:
    data: dict[str, Any]
    retrieved_at: datetime


class Store(Protocol):
    async def get_profile(self, uid: str) -> FamilyProfile | None: ...
    async def put_profile(self, uid: str, profile: FamilyProfile) -> None: ...
    async def list_watchlist(self, uid: str) -> list[WatchlistItem]: ...
    async def put_watchlist_item(self, uid: str, item: WatchlistItem) -> None: ...
    async def delete_watchlist_item(self, uid: str, key: str) -> None: ...
    async def list_marks(self, uid: str) -> list[TitleMark]: ...
    async def get_mark(self, uid: str, key: str) -> TitleMark | None: ...
    async def put_mark(self, uid: str, mark: TitleMark) -> None: ...
    async def delete_mark(self, uid: str, key: str) -> None: ...
    async def list_estimated(self, uid: str) -> list[EstimatedTitle]: ...
    async def put_estimated(self, uid: str, item: EstimatedTitle) -> None: ...
    async def delete_estimated(self, uid: str, key: str) -> None: ...
    async def get_member(self, uid: str) -> Member | None: ...
    async def put_member(self, member: Member) -> None: ...
    async def delete_member(self, uid: str) -> None: ...
    async def list_members(self, family_id: str) -> list[Member]: ...
    async def put_invite(self, invite: Invite) -> None: ...
    async def get_invite(self, token: str) -> Invite | None: ...
    async def claim_invite(self, token: str, uid: str, now: datetime) -> Invite | None:
        """Marks an unused, unexpired invite as used by `uid` and returns it, atomically; None if
        it does not exist, expired or was already used."""
        ...

    async def take_quota(
        self, family_id: str, kind: str, day: date, limit: int | None
    ) -> int | None:
        """Counts one `kind` request for the family on `day` and returns how many it has made that
        day, this one included, or None (counting nothing) when `limit` is already used up. No
        limit only counts. Atomic."""
        ...

    async def put_ask_log(self, record: dict[str, Any]) -> None: ...
    async def get_ask_log(self, log_id: str) -> dict[str, Any] | None: ...
    async def update_ask_log(
        self, log_id: str, changes: dict[str, Any], event: dict[str, Any] | None = None
    ) -> None:
        """Sets `changes` on a record and appends `event` to its events, if given."""
        ...

    async def list_ask_logs(self, since: datetime, limit: int) -> list[dict[str, Any]]:
        """Records made at or after `since`, newest first."""
        ...

    async def cache_get(self, key: str, max_age: timedelta) -> Cached | None: ...
    async def cache_delete(self, key: str) -> None: ...
    async def cache_put(self, key: str, data: dict[str, Any], ttl: timedelta) -> datetime:
        """Stores `data` and returns its retrieval time."""
        ...


def _now() -> datetime:
    return datetime.now(UTC)


class MemoryStore:
    def __init__(self) -> None:
        self._profiles: dict[str, FamilyProfile] = {}
        self._watchlists: dict[str, dict[str, WatchlistItem]] = {}
        self._marks: dict[str, dict[str, TitleMark]] = {}
        self._estimated: dict[str, dict[str, EstimatedTitle]] = {}
        self._cache: dict[str, Cached] = {}
        self._members: dict[str, Member] = {}
        self._invites: dict[str, Invite] = {}
        self._usage: dict[tuple[str, str, date], int] = {}
        self._ask_logs: dict[str, dict[str, Any]] = {}

    async def get_profile(self, uid: str) -> FamilyProfile | None:
        return self._profiles.get(uid)

    async def put_profile(self, uid: str, profile: FamilyProfile) -> None:
        self._profiles[uid] = profile

    async def list_watchlist(self, uid: str) -> list[WatchlistItem]:
        items = self._watchlists.get(uid, {}).values()
        return sorted(items, key=lambda i: i.added_at, reverse=True)

    async def put_watchlist_item(self, uid: str, item: WatchlistItem) -> None:
        self._watchlists.setdefault(uid, {})[item.title.key] = item

    async def delete_watchlist_item(self, uid: str, key: str) -> None:
        self._watchlists.get(uid, {}).pop(key, None)

    async def list_marks(self, uid: str) -> list[TitleMark]:
        items = self._marks.get(uid, {}).values()
        return sorted(items, key=lambda m: m.updated_at, reverse=True)

    async def get_mark(self, uid: str, key: str) -> TitleMark | None:
        return self._marks.get(uid, {}).get(key)

    async def put_mark(self, uid: str, mark: TitleMark) -> None:
        self._marks.setdefault(uid, {})[mark.title.key] = mark

    async def delete_mark(self, uid: str, key: str) -> None:
        self._marks.get(uid, {}).pop(key, None)

    async def list_estimated(self, uid: str) -> list[EstimatedTitle]:
        items = self._estimated.get(uid, {}).values()
        return sorted(items, key=lambda i: i.noted_at, reverse=True)

    async def put_estimated(self, uid: str, item: EstimatedTitle) -> None:
        self._estimated.setdefault(uid, {})[item.title.key] = item

    async def delete_estimated(self, uid: str, key: str) -> None:
        self._estimated.get(uid, {}).pop(key, None)

    async def get_member(self, uid: str) -> Member | None:
        return self._members.get(uid)

    async def put_member(self, member: Member) -> None:
        self._members[member.uid] = member

    async def delete_member(self, uid: str) -> None:
        self._members.pop(uid, None)

    async def list_members(self, family_id: str) -> list[Member]:
        members = [m for m in self._members.values() if m.family_id == family_id]
        return sorted(members, key=lambda m: m.joined_at)

    async def put_invite(self, invite: Invite) -> None:
        self._invites[invite.token] = invite

    async def get_invite(self, token: str) -> Invite | None:
        return self._invites.get(token)

    async def claim_invite(self, token: str, uid: str, now: datetime) -> Invite | None:
        invite = self._invites.get(token)
        if invite is None or invite.expires_at <= now or invite.used_by is not None:
            return None
        self._invites[token] = invite = invite.model_copy(update={"used_by": uid})
        return invite

    async def take_quota(
        self, family_id: str, kind: str, day: date, limit: int | None
    ) -> int | None:
        used = self._usage.get((family_id, kind, day), 0)
        if limit is not None and used >= limit:
            return None
        self._usage[(family_id, kind, day)] = used + 1
        return used + 1

    async def put_ask_log(self, record: dict[str, Any]) -> None:
        self._ask_logs[record["id"]] = {**record, "events": list(record.get("events") or [])}

    async def get_ask_log(self, log_id: str) -> dict[str, Any] | None:
        record = self._ask_logs.get(log_id)
        return {**record, "events": list(record["events"])} if record else None

    async def update_ask_log(
        self, log_id: str, changes: dict[str, Any], event: dict[str, Any] | None = None
    ) -> None:
        record = self._ask_logs.get(log_id)
        if record is None:
            return
        record.update(changes)
        if event is not None:
            record["events"].append(event)

    async def list_ask_logs(self, since: datetime, limit: int) -> list[dict[str, Any]]:
        found = [r for r in self._ask_logs.values() if r["at"] >= since]
        found.sort(key=lambda r: r["at"], reverse=True)
        return [{**r, "events": list(r["events"])} for r in found[:limit]]

    async def cache_get(self, key: str, max_age: timedelta) -> Cached | None:
        hit = self._cache.get(key)
        if hit is None or _now() - hit.retrieved_at > max_age:
            return None
        return hit

    async def cache_delete(self, key: str) -> None:
        self._cache.pop(key, None)

    async def cache_put(self, key: str, data: dict[str, Any], ttl: timedelta) -> datetime:
        now = _now()
        self._cache[key] = Cached(data=data, retrieved_at=now)
        return now


def _doc_id(key: str) -> str:
    # Firestore document ids cannot contain "/"; cache keys are ours, so this never collides.
    return key.replace("/", "|")


class FirestoreStore:
    def __init__(self, project: str | None = None, database: str = "(default)") -> None:
        # Imported here so tests and local runs never need Google credentials.
        from google.cloud import firestore

        self._db = firestore.AsyncClient(project=project, database=database)

    def _family(self, uid: str) -> Any:
        return self._db.collection("families").document(uid)

    async def get_profile(self, uid: str) -> FamilyProfile | None:
        snap = await self._family(uid).get()
        if not snap.exists:
            return None
        data = snap.to_dict() or {}
        data.pop("updated_at", None)
        return FamilyProfile.model_validate(data)

    async def put_profile(self, uid: str, profile: FamilyProfile) -> None:
        await self._family(uid).set({**profile.model_dump(mode="json"), "updated_at": _now()})

    async def list_watchlist(self, uid: str) -> list[WatchlistItem]:
        query = (
            self._family(uid).collection("watchlist").order_by("added_at", direction="DESCENDING")
        )
        return [WatchlistItem.model_validate(snap.to_dict()) async for snap in query.stream()]

    async def put_watchlist_item(self, uid: str, item: WatchlistItem) -> None:
        doc = self._family(uid).collection("watchlist").document(_doc_id(item.title.key))
        data = item.model_dump(mode="json")
        data["added_at"] = item.added_at  # a real timestamp, so order_by sorts by time
        await doc.set(data)

    async def delete_watchlist_item(self, uid: str, key: str) -> None:
        await self._family(uid).collection("watchlist").document(_doc_id(key)).delete()

    async def list_marks(self, uid: str) -> list[TitleMark]:
        query = (
            self._family(uid).collection("titles").order_by("updated_at", direction="DESCENDING")
        )
        return [TitleMark.model_validate(snap.to_dict()) async for snap in query.stream()]

    async def get_mark(self, uid: str, key: str) -> TitleMark | None:
        snap = await self._family(uid).collection("titles").document(_doc_id(key)).get()
        return TitleMark.model_validate(snap.to_dict()) if snap.exists else None

    async def put_mark(self, uid: str, mark: TitleMark) -> None:
        doc = self._family(uid).collection("titles").document(_doc_id(mark.title.key))
        data = mark.model_dump(mode="json")
        data["updated_at"] = mark.updated_at  # a real timestamp, so order_by sorts by time
        await doc.set(data)

    async def delete_mark(self, uid: str, key: str) -> None:
        await self._family(uid).collection("titles").document(_doc_id(key)).delete()

    async def list_estimated(self, uid: str) -> list[EstimatedTitle]:
        query = (
            self._family(uid)
            .collection("age_estimates")
            .order_by("noted_at", direction="DESCENDING")
        )
        return [EstimatedTitle.model_validate(snap.to_dict()) async for snap in query.stream()]

    async def put_estimated(self, uid: str, item: EstimatedTitle) -> None:
        doc = self._family(uid).collection("age_estimates").document(_doc_id(item.title.key))
        data = item.model_dump(mode="json")
        # Real timestamps, so order_by sorts by time.
        data.update(noted_at=item.noted_at, estimated_at=item.estimated_at)
        await doc.set(data)

    async def delete_estimated(self, uid: str, key: str) -> None:
        await self._family(uid).collection("age_estimates").document(_doc_id(key)).delete()

    async def get_member(self, uid: str) -> Member | None:
        snap = await self._db.collection("members").document(uid).get()
        return Member.model_validate(snap.to_dict()) if snap.exists else None

    async def put_member(self, member: Member) -> None:
        data = member.model_dump(mode="json")
        data["joined_at"] = member.joined_at
        await self._db.collection("members").document(member.uid).set(data)

    async def delete_member(self, uid: str) -> None:
        await self._db.collection("members").document(uid).delete()

    async def list_members(self, family_id: str) -> list[Member]:
        query = self._db.collection("members").where("family_id", "==", family_id)
        members = [Member.model_validate(snap.to_dict()) async for snap in query.stream()]
        return sorted(members, key=lambda m: m.joined_at)

    async def put_invite(self, invite: Invite) -> None:
        data = invite.model_dump(mode="json")
        data.update(created_at=invite.created_at, expires_at=invite.expires_at)
        await self._db.collection("invites").document(invite.token).set(data)

    async def get_invite(self, token: str) -> Invite | None:
        snap = await self._db.collection("invites").document(token).get()
        return Invite.model_validate(snap.to_dict()) if snap.exists else None

    async def claim_invite(self, token: str, uid: str, now: datetime) -> Invite | None:
        from google.cloud import firestore

        doc = self._db.collection("invites").document(token)

        @firestore.async_transactional
        async def claim(transaction: Any) -> Invite | None:
            snap = await doc.get(transaction=transaction)
            if not snap.exists:
                return None
            invite = Invite.model_validate(snap.to_dict())
            if invite.expires_at <= now or invite.used_by is not None:
                return None
            transaction.update(doc, {"used_by": uid, "used_at": now})
            return invite.model_copy(update={"used_by": uid})

        return await claim(self._db.transaction())

    async def take_quota(
        self, family_id: str, kind: str, day: date, limit: int | None
    ) -> int | None:
        from google.cloud import firestore

        doc = self._db.collection("usage").document(f"{family_id}_{day.isoformat()}")
        # Kept a day past its own, so a late request near midnight still finds it.
        expire_at = datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=2)

        @firestore.async_transactional
        async def take(transaction: Any) -> int | None:
            snap = await doc.get(transaction=transaction)
            used = int((snap.to_dict() or {}).get(kind, 0)) if snap.exists else 0
            if limit is not None and used >= limit:
                return None
            transaction.set(doc, {kind: used + 1, "expire_at": expire_at}, merge=True)
            return used + 1

        return await take(self._db.transaction())

    def _ask_log(self, log_id: str) -> Any:
        return self._db.collection("ask_logs").document(log_id)

    async def put_ask_log(self, record: dict[str, Any]) -> None:
        await self._ask_log(record["id"]).set(record)

    async def get_ask_log(self, log_id: str) -> dict[str, Any] | None:
        snap = await self._ask_log(log_id).get()
        return snap.to_dict() if snap.exists else None

    async def update_ask_log(
        self, log_id: str, changes: dict[str, Any], event: dict[str, Any] | None = None
    ) -> None:
        from google.api_core import exceptions
        from google.cloud import firestore

        update = dict(changes)
        if event is not None:
            update["events"] = firestore.ArrayUnion([event])
        if not update:
            return
        try:
            await self._ask_log(log_id).update(update)
        except exceptions.NotFound:  # expired, or never written
            return

    async def list_ask_logs(self, since: datetime, limit: int) -> list[dict[str, Any]]:
        from google.cloud.firestore_v1.base_query import FieldFilter

        query = (
            self._db.collection("ask_logs")
            .where(filter=FieldFilter("at", ">=", since))
            .order_by("at", direction="DESCENDING")
            .limit(limit)
        )
        return [snap.to_dict() async for snap in query.stream()]

    async def cache_get(self, key: str, max_age: timedelta) -> Cached | None:
        snap = await self._db.collection("cache").document(_doc_id(key)).get()
        if not snap.exists:
            return None
        doc = snap.to_dict() or {}
        retrieved_at = doc.get("retrieved_at")
        if not isinstance(retrieved_at, datetime) or _now() - retrieved_at > max_age:
            return None
        return Cached(data=json.loads(doc.get("payload") or "{}"), retrieved_at=retrieved_at)

    async def cache_delete(self, key: str) -> None:
        await self._db.collection("cache").document(_doc_id(key)).delete()

    async def cache_put(self, key: str, data: dict[str, Any], ttl: timedelta) -> datetime:
        now = _now()
        await (
            self._db.collection("cache")
            .document(_doc_id(key))
            .set(
                # A JSON string, not a map: API payloads may hold field names or nesting Firestore
                # maps do not allow ("watch/providers", arrays of arrays).
                {"payload": json.dumps(data), "retrieved_at": now, "expire_at": now + ttl}
            )
        )


def build_store(kind: str, *, project: str | None = None, database: str = "(default)") -> Store:
    if kind == "memory":
        return MemoryStore()
    if kind == "firestore":
        return FirestoreStore(project=project, database=database)
    raise ValueError(f"NIDO_STORE must be 'memory' or 'firestore', got {kind!r}")
