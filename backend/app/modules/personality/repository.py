"""MongoDB repository for immutable `personality_profiles` and singleton `personality_state`."""

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pydantic import ValidationError
from pymongo import DESCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app.modules.personality.models import (
    PERSONALITY_EPISTEMIC_NOTICE,
    ActivePersonalityPointer,
    PersonalityProfileRecord,
    RoleInstructionMap,
    RoleToneMap,
)

UNIQUE_VERSION_INDEX_NAME = "uniq_personality_version"
STATE_COLLECTION_NAME = "personality_state"
ACTIVE_POINTER_ID = "active_personality_pointer"


def utc_now_ms() -> datetime:
    """Return UTC datetime truncated to millisecond precision (matches BSON)."""
    now = datetime.now(timezone.utc)
    return now.replace(microsecond=(now.microsecond // 1000) * 1000)


def _ensure_utc(value: Any) -> datetime:
    """Normalize naive datetimes returned by MongoDB drivers to UTC."""
    if not isinstance(value, datetime):
        return utc_now_ms()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_object_id(raw_id: str) -> ObjectId | None:
    """Safely parse a string ObjectId or return None when malformed."""
    try:
        return ObjectId(raw_id)
    except (InvalidId, TypeError):
        return None


class DuplicatePersonalityVersionError(Exception):
    """Raised when attempting to insert a duplicate personality version number."""


class PointerAlreadyExistsError(Exception):
    """Raised when the singleton active personality pointer already exists."""


class InvalidPersonalityRecordError(Exception):
    """Raised when a stored personality profile or pointer document is malformed."""


class PersonalityRepository:
    """Async MongoDB repository for `personality_profiles` and `personality_state`.

    `personality_profiles` documents are strictly immutable write-once records; no
    update method exists on `personality_profiles`. Active version state lives
    exclusively in the singleton `personality_state` document
    (`_id='active_personality_pointer'`) updated via single-document atomic CAS.
    """

    COLLECTION_NAME = "personality_profiles"
    STATE_COLLECTION_NAME = STATE_COLLECTION_NAME

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._collection = db[self.COLLECTION_NAME]
        self._state_collection = db[self.STATE_COLLECTION_NAME]

    @staticmethod
    def _to_pointer(doc: dict[str, Any]) -> ActivePersonalityPointer:
        try:
            activated_by = doc.get("activated_by")
            return ActivePersonalityPointer(
                active_version=int(doc["active_version"]),
                state_version=int(doc["state_version"]),
                activated_by=str(activated_by) if activated_by is not None else None,
                activated_at=_ensure_utc(doc["activated_at"]),
            )
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise InvalidPersonalityRecordError(
                "Stored active personality pointer failed validation."
            ) from exc

    @staticmethod
    def _to_record(
        doc: dict[str, Any],
        *,
        pointer: ActivePersonalityPointer | None = None,
    ) -> PersonalityProfileRecord:
        copied = dict(doc)
        doc_id = str(copied.pop("_id"))
        try:
            version = int(copied["version"])
            is_active = pointer is not None and version == pointer.active_version
            tone_by_role = RoleToneMap(**copied["tone_by_role"])
            role_instructions = RoleInstructionMap(**copied["role_instructions"])
            return PersonalityProfileRecord(
                id=doc_id,
                version=version,
                is_active=is_active,
                name=str(copied["name"]),
                core_traits=[str(t) for t in copied.get("core_traits", [])],
                tone_by_role=tone_by_role,
                role_instructions=role_instructions,
                boundaries=[str(b) for b in copied.get("boundaries", [])],
                style_examples=[str(s) for s in copied.get("style_examples", [])],
                epistemic_notice=str(
                    copied.get("epistemic_notice", PERSONALITY_EPISTEMIC_NOTICE)
                ),
                created_by=(
                    str(copied["created_by"])
                    if copied.get("created_by") is not None
                    else None
                ),
                created_at=_ensure_utc(copied["created_at"]),
                activated_by=pointer.activated_by if is_active and pointer else None,
                activated_at=pointer.activated_at if is_active and pointer else None,
            )
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise InvalidPersonalityRecordError(
                "Stored personality profile record failed validation."
            ) from exc

    async def get_by_version(
        self,
        version: int,
        *,
        pointer: ActivePersonalityPointer | None = None,
    ) -> PersonalityProfileRecord | None:
        """Fetch an immutable personality version, projecting active status from `pointer`."""
        doc = await self._collection.find_one({"version": int(version)})
        if doc is None:
            return None
        return self._to_record(doc, pointer=pointer)

    async def get_latest_version_number(self) -> int:
        """Return the highest stored version number, or 0 if collection is empty."""
        cursor = (
            self._collection.find({}, {"version": 1}).sort("version", DESCENDING).limit(1)
        )
        docs = await cursor.to_list(length=1)
        if not docs:
            return 0
        return int(docs[0]["version"])

    async def count_versions(self) -> int:
        """Return total count of stored personality profile versions."""
        return int(await self._collection.count_documents({}))

    async def list_versions(
        self,
        *,
        pointer: ActivePersonalityPointer | None,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[PersonalityProfileRecord], int]:
        """List personality profile versions ordered newest version first."""
        bounded_limit = max(1, min(limit, 200))
        bounded_skip = max(0, skip)

        total = await self._collection.count_documents({})
        cursor = (
            self._collection.find({})
            .sort([("version", DESCENDING), ("_id", DESCENDING)])
            .skip(bounded_skip)
            .limit(bounded_limit)
        )
        docs = await cursor.to_list(length=bounded_limit)
        return [self._to_record(doc, pointer=pointer) for doc in docs], int(total)

    async def insert_version(
        self,
        *,
        version: int,
        name: str,
        core_traits: list[str],
        tone_by_role: dict[str, Any],
        role_instructions: dict[str, Any],
        boundaries: list[str],
        style_examples: list[str],
        created_by: str | None,
        created_at: datetime | None = None,
        pointer: ActivePersonalityPointer | None = None,
    ) -> PersonalityProfileRecord:
        """Insert a new immutable personality version document without activation state."""
        timestamp = created_at or utc_now_ms()
        payload: dict[str, Any] = {
            "version": int(version),
            "name": name,
            "core_traits": list(core_traits),
            "tone_by_role": dict(tone_by_role),
            "role_instructions": dict(role_instructions),
            "boundaries": list(boundaries),
            "style_examples": list(style_examples),
            "epistemic_notice": PERSONALITY_EPISTEMIC_NOTICE,
            "created_by": created_by,
            "created_at": timestamp,
        }
        try:
            result = await self._collection.insert_one(payload)
        except DuplicateKeyError as exc:
            raise DuplicatePersonalityVersionError(
                f"Personality version {version} already exists."
            ) from exc

        payload["_id"] = result.inserted_id
        return self._to_record(payload, pointer=pointer)

    async def delete_version_for_rollback(self, profile_id: str) -> bool:
        """Rollback-only deletion of a newly created, unreferenced draft version."""
        oid = _parse_object_id(profile_id)
        if oid is None:
            return False
        result = await self._collection.delete_one({"_id": oid})
        return result.deleted_count == 1

    async def find_legacy_active_documents(self) -> list[dict[str, Any]]:
        """Read-only lookup for legacy pre-pointer `is_active: True` profile docs."""
        cursor = self._collection.find({"is_active": True}).sort("version", DESCENDING)
        return await cursor.to_list(length=10)

    async def find_raw_version_document(self, version: int) -> dict[str, Any] | None:
        """Read-only lookup of a raw `personality_profiles` document by version."""
        return await self._collection.find_one({"version": int(version)})

    async def get_active_pointer(self) -> ActivePersonalityPointer | None:
        """Read the singleton active personality pointer from `personality_state`."""
        doc = await self._state_collection.find_one({"_id": ACTIVE_POINTER_ID})
        if doc is None:
            return None
        return self._to_pointer(doc)

    async def insert_active_pointer(
        self,
        *,
        active_version: int,
        state_version: int = 1,
        activated_by: str | None = None,
        activated_at: datetime | None = None,
    ) -> ActivePersonalityPointer:
        """Create the singleton active personality pointer idempotently."""
        timestamp = activated_at or utc_now_ms()
        payload: dict[str, Any] = {
            "_id": ACTIVE_POINTER_ID,
            "active_version": int(active_version),
            "state_version": int(state_version),
            "activated_by": activated_by,
            "activated_at": timestamp,
        }
        try:
            await self._state_collection.insert_one(payload)
        except DuplicateKeyError as exc:
            raise PointerAlreadyExistsError(
                "Active personality pointer already exists."
            ) from exc
        return self._to_pointer(payload)

    async def compare_and_swap_active_pointer(
        self,
        *,
        expected_active_version: int,
        expected_state_version: int,
        new_active_version: int,
        activated_by: str | None,
        activated_at: datetime,
    ) -> ActivePersonalityPointer | None:
        """Atomically update the active pointer iff expected version & state_version match."""
        doc = await self._state_collection.find_one_and_update(
            {
                "_id": ACTIVE_POINTER_ID,
                "active_version": int(expected_active_version),
                "state_version": int(expected_state_version),
            },
            {
                "$set": {
                    "active_version": int(new_active_version),
                    "activated_by": activated_by,
                    "activated_at": activated_at,
                },
                "$inc": {"state_version": 1},
            },
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            return None
        return self._to_pointer(doc)
