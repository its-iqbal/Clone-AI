"""MongoDB user repository using PyMongo AsyncMongoClient."""

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pydantic import ValidationError
from pymongo import DESCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app.modules.auth.models import UserCreate, UserRecord
from app.modules.permissions.models import Role, resolve_scopes_for_role

SINGLE_OWNER_INDEX_NAME = "uniq_single_owner"
UNIQUE_FIREBASE_UID_INDEX_NAME = "uniq_firebase_uid"


def _utc_now_ms() -> datetime:
    """Return UTC datetime truncated to millisecond precision (matches BSON)."""
    now = datetime.now(timezone.utc)
    return now.replace(microsecond=(now.microsecond // 1000) * 1000)


class OwnerAlreadyExistsError(Exception):
    """Raised when attempting to bootstrap a second OWNER."""


class UserAlreadyExistsError(Exception):
    """Raised when provisioning a duplicate firebase_uid or email."""


class InvalidUserRecordError(Exception):
    """Raised when a stored user document cannot be safely interpreted."""


class ConcurrentModificationError(Exception):
    """Raised when a conditional update fails due to a concurrent modification."""


class UserRepository:
    """Data access layer for the `users` collection.

    Roles are read from server-side MongoDB records. Effective visibility
    scopes are ALWAYS derived from the role; stored `allowed_scopes` values
    are never treated as an authorization source.
    """

    COLLECTION_NAME = "users"

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._collection = db[self.COLLECTION_NAME]

    @staticmethod
    def _parse_object_id(user_id: str) -> ObjectId | None:
        """Safely parse a string ObjectId or return None if invalid."""
        try:
            return ObjectId(user_id)
        except (InvalidId, TypeError):
            return None

    @staticmethod
    def _to_record(doc: dict[str, Any]) -> UserRecord:
        """Convert a raw MongoDB document into a UserRecord (fail closed).

        - Unknown/missing roles raise InvalidUserRecordError.
        - Stored `allowed_scopes` are discarded and replaced with role scopes.
        - `is_active` grants access only when stored as boolean `True`.
        """
        data = dict(doc)
        doc_id = str(data.pop("_id"))
        try:
            role = Role(data.get("role"))
        except ValueError as exc:
            raise InvalidUserRecordError(
                "Stored user record has an unrecognized role."
            ) from exc

        data["role"] = role
        data["allowed_scopes"] = resolve_scopes_for_role(role)
        data["is_active"] = data.get("is_active") is True
        try:
            return UserRecord(id=doc_id, **data)
        except ValidationError as exc:
            raise InvalidUserRecordError(
                "Stored user record failed validation."
            ) from exc

    async def find_by_firebase_uid(self, firebase_uid: str) -> UserRecord | None:
        """Return the provisioned UserRecord or None (never auto-provisions)."""
        doc = await self._collection.find_one({"firebase_uid": firebase_uid})
        if doc is None:
            return None
        return self._to_record(doc)

    async def find_by_id(self, user_id: str) -> UserRecord | None:
        """Return UserRecord by string ObjectId or None if invalid/missing."""
        oid = self._parse_object_id(user_id)
        if oid is None:
            return None
        doc = await self._collection.find_one({"_id": oid})
        if doc is None:
            return None
        return self._to_record(doc)

    async def list_users(
        self, *, skip: int = 0, limit: int = 50
    ) -> tuple[list[UserRecord], int]:
        """Return paginated UserRecords ordered newest-first alongside total count."""
        bounded_limit = max(1, min(limit, 200))
        bounded_skip = max(0, skip)
        total = await self._collection.count_documents({})
        cursor = (
            self._collection.find({})
            .sort("created_at", DESCENDING)
            .skip(bounded_skip)
            .limit(bounded_limit)
        )
        docs = await cursor.to_list(length=bounded_limit)
        return ([self._to_record(doc) for doc in docs], total)

    async def count_owners(self) -> int:
        """Return the number of OWNER documents in `users`."""
        return await self._collection.count_documents({"role": Role.OWNER.value})

    async def has_single_owner_index(self) -> bool:
        """Return True only if the unique partial single-OWNER index exists."""
        info = await self._collection.index_information()
        idx = info.get(SINGLE_OWNER_INDEX_NAME)
        if not idx or idx.get("unique") is not True:
            return False
        partial = idx.get("partialFilterExpression")
        if partial is None or dict(partial) != {"role": Role.OWNER.value}:
            return False
        keys = [field for field, _direction in idx.get("key", [])]
        return keys == ["role"]

    async def has_unique_firebase_uid_index(self) -> bool:
        """Return True only if a unique index on `firebase_uid` exists."""
        info = await self._collection.index_information()
        idx = info.get(UNIQUE_FIREBASE_UID_INDEX_NAME)
        if not idx or idx.get("unique") is not True:
            return False
        keys = [field for field, _direction in idx.get("key", [])]
        return keys == ["firebase_uid"]

    async def create_user(self, payload: UserCreate) -> UserRecord:
        """Provision a non-owner user record. Rejects OWNER creation."""
        if payload.role == Role.OWNER:
            raise ValueError(
                "Ordinary user provisioning cannot create an OWNER; use bootstrap."
            )
        now = _utc_now_ms()
        doc: dict[str, Any] = {
            "firebase_uid": payload.firebase_uid,
            "email": payload.email.lower().strip(),
            "display_name": payload.display_name.strip(),
            "role": payload.role.value,
            # Stored for readability only; never read back as authorization.
            "allowed_scopes": [s.value for s in resolve_scopes_for_role(payload.role)],
            "can_access_cloned_voice": payload.can_access_cloned_voice,
            "can_access_avatar": payload.can_access_avatar,
            "is_active": payload.is_active,
            "created_at": now,
            "updated_at": now,
            "last_login_at": None,
        }
        try:
            result = await self._collection.insert_one(doc)
        except DuplicateKeyError as exc:
            raise UserAlreadyExistsError(
                "A user with this Firebase UID or email already exists."
            ) from exc
        doc["_id"] = result.inserted_id
        return self._to_record(doc)

    async def update_profile(
        self,
        user_id: str,
        *,
        display_name: str | None = None,
        can_access_cloned_voice: bool | None = None,
        can_access_avatar: bool | None = None,
        expected_updated_at: datetime | None = None,
    ) -> UserRecord | None:
        """Update permitted profile fields using an explicit allowlist."""
        oid = self._parse_object_id(user_id)
        if oid is None:
            return None

        updates: dict[str, Any] = {"updated_at": _utc_now_ms()}
        if display_name is not None:
            updates["display_name"] = display_name.strip()
        if can_access_cloned_voice is not None:
            updates["can_access_cloned_voice"] = can_access_cloned_voice
        if can_access_avatar is not None:
            updates["can_access_avatar"] = can_access_avatar

        query: dict[str, Any] = {"_id": oid}
        if expected_updated_at is not None:
            query["updated_at"] = expected_updated_at

        doc = await self._collection.find_one_and_update(
            query,
            {"$set": updates},
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            if expected_updated_at is not None and await self._collection.find_one({"_id": oid}) is not None:
                raise ConcurrentModificationError("User record was modified concurrently.")
            return None
        return self._to_record(doc)

    async def update_active_status(
        self,
        user_id: str,
        *,
        is_active: bool,
        expected_updated_at: datetime | None = None,
    ) -> UserRecord | None:
        """Activate or deactivate a non-owner user (OWNER immutable at DB filter)."""
        oid = self._parse_object_id(user_id)
        if oid is None:
            return None

        query: dict[str, Any] = {"_id": oid, "role": {"$ne": Role.OWNER.value}}
        if expected_updated_at is not None:
            query["updated_at"] = expected_updated_at

        doc = await self._collection.find_one_and_update(
            query,
            {"$set": {"is_active": is_active, "updated_at": _utc_now_ms()}},
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            if expected_updated_at is not None:
                existing = await self._collection.find_one({"_id": oid})
                if existing is not None and existing.get("role") != Role.OWNER.value:
                    raise ConcurrentModificationError("User record was modified concurrently.")
            return None
        return self._to_record(doc)

    async def update_role(
        self,
        user_id: str,
        *,
        new_role: Role,
        expected_updated_at: datetime | None = None,
    ) -> UserRecord | None:
        """Change a non-owner user's role. Rejects OWNER promotion or mutation."""
        if new_role == Role.OWNER:
            raise ValueError(
                "Promoting a user to OWNER via API is prohibited."
            )
        oid = self._parse_object_id(user_id)
        if oid is None:
            return None

        query: dict[str, Any] = {"_id": oid, "role": {"$ne": Role.OWNER.value}}
        if expected_updated_at is not None:
            query["updated_at"] = expected_updated_at

        doc = await self._collection.find_one_and_update(
            query,
            {
                "$set": {
                    "role": new_role.value,
                    "allowed_scopes": [
                        s.value for s in resolve_scopes_for_role(new_role)
                    ],
                    "updated_at": _utc_now_ms(),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            if expected_updated_at is not None:
                existing = await self._collection.find_one({"_id": oid})
                if existing is not None and existing.get("role") != Role.OWNER.value:
                    raise ConcurrentModificationError("User record was modified concurrently.")
            return None
        return self._to_record(doc)

    async def delete_non_owner_for_rollback(self, user_id: str) -> bool:
        """Compensating delete used ONLY when provisioning cannot be audited."""
        oid = self._parse_object_id(user_id)
        if oid is None:
            return False
        result = await self._collection.delete_one(
            {"_id": oid, "role": {"$ne": Role.OWNER.value}}
        )
        return result.deleted_count == 1

    async def restore_for_audit_rollback(
        self,
        user_id: str,
        *,
        previous: UserRecord,
        current_updated_at: datetime,
    ) -> bool:
        """Compensating restore used ONLY when an update's audit write fails."""
        oid = self._parse_object_id(user_id)
        if oid is None:
            return False

        query: dict[str, Any] = {"_id": oid, "updated_at": current_updated_at}
        if previous.role != Role.OWNER:
            query["role"] = {"$ne": Role.OWNER.value}

        result = await self._collection.update_one(
            query,
            {
                "$set": {
                    "display_name": previous.display_name,
                    "can_access_cloned_voice": previous.can_access_cloned_voice,
                    "can_access_avatar": previous.can_access_avatar,
                    "is_active": previous.is_active,
                    "role": previous.role.value,
                    "allowed_scopes": [
                        s.value for s in resolve_scopes_for_role(previous.role)
                    ],
                    "updated_at": previous.updated_at,
                }
            },
        )
        return result.modified_count == 1

    async def create_owner_atomic(
        self,
        *,
        firebase_uid: str,
        email: str,
        display_name: str,
    ) -> UserRecord:
        """Atomically create the sole OWNER account.

        Relies on the MongoDB unique partial index `uniq_single_owner`
        (`role == "OWNER"`) so concurrent bootstrap runs cannot create
        multiple OWNER accounts.
        """
        now = _utc_now_ms()
        doc: dict[str, Any] = {
            "firebase_uid": firebase_uid.strip(),
            "email": email.lower().strip(),
            "display_name": display_name.strip(),
            "role": Role.OWNER.value,
            "allowed_scopes": [s.value for s in resolve_scopes_for_role(Role.OWNER)],
            "can_access_cloned_voice": True,
            "can_access_avatar": True,
            "is_active": True,
            "created_at": now,
            "updated_at": now,
            "last_login_at": None,
        }
        try:
            result = await self._collection.insert_one(doc)
        except DuplicateKeyError as exc:
            raise OwnerAlreadyExistsError(
                "OWNER account already exists or conflicts with an existing user."
            ) from exc
        doc["_id"] = result.inserted_id
        return self._to_record(doc)

    async def delete_owner_for_bootstrap_rollback(self, user_id: str) -> bool:
        """Compensating delete used ONLY when bootstrap cannot be audited.

        Deletes strictly by `_id` AND `role == OWNER`; returns True if removed.
        """
        oid = self._parse_object_id(user_id)
        if oid is None:
            return False
        result = await self._collection.delete_one(
            {"_id": oid, "role": Role.OWNER.value}
        )
        return result.deleted_count == 1

    async def update_last_login(self, firebase_uid: str) -> None:
        """Update `last_login_at` for the given Firebase UID."""
        now = _utc_now_ms()
        await self._collection.update_one(
            {"firebase_uid": firebase_uid},
            {"$set": {"last_login_at": now, "updated_at": now}},
        )
