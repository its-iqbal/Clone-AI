"""MongoDB repositories for `conversations` and `messages` collections."""

from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from app.modules.auth.models import AuthenticatedUser
from app.modules.intelligence.guards import ConversationConcurrencyError
from app.modules.intelligence.models import (
    AttachmentRecord,
    CitationRecord,
    ConversationChannel,
    ConversationRecord,
    EpistemicTier,
    MessageRecord,
    MessageSender,
)
from app.modules.permissions.models import (
    ConversationAction,
    VisibilityScope,
    resolve_scopes_for_role,
)
from app.modules.permissions.service import (
    AuthorizationError,
    build_conversation_access_filter,
    build_message_access_filter,
    can_access_citation,
    can_access_message,
    filter_authorized_attachments,
    is_scope_at_least_as_restrictive,
    is_scope_no_more_restrictive,
)
from app.providers.vector_store import VerificationStatus

logger = logging.getLogger(__name__)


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


class ConversationRepository:
    """Async MongoDB data access layer for `conversations`."""

    COLLECTION_NAME = "conversations"

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._collection = db[self.COLLECTION_NAME]

    @staticmethod
    def _to_record(doc: dict[str, Any]) -> ConversationRecord:
        copied = dict(doc)
        doc_id = str(copied.pop("_id"))
        return ConversationRecord(
            id=doc_id,
            user_id=str(copied["user_id"]),
            shared_with_user_ids=[
                str(uid) for uid in copied.get("shared_with_user_ids", [])
            ],
            title=str(copied["title"]),
            channel=ConversationChannel(copied.get("channel", ConversationChannel.TEXT)),
            visibility_scope=VisibilityScope(copied["visibility_scope"]),
            personality_version=int(copied.get("personality_version", 0)),
            version=int(copied.get("version", 1)),
            created_at=_ensure_utc(copied["created_at"]),
            updated_at=_ensure_utc(copied["updated_at"]),
        )

    async def create_conversation(
        self,
        *,
        user_id: str,
        title: str,
        visibility_scope: VisibilityScope,
        channel: ConversationChannel = ConversationChannel.TEXT,
        shared_with_user_ids: list[str] | None = None,
        personality_version: int = 0,
        now: datetime | None = None,
    ) -> ConversationRecord:
        """Persist a new conversation owned by `user_id`."""
        timestamp = now or utc_now_ms()
        unique_shared = list(dict.fromkeys(shared_with_user_ids or []))
        payload: dict[str, Any] = {
            "user_id": user_id,
            "shared_with_user_ids": unique_shared,
            "title": title,
            "channel": channel.value,
            "visibility_scope": visibility_scope.value,
            "personality_version": int(personality_version),
            "version": 1,
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        result = await self._collection.insert_one(payload)
        payload["_id"] = result.inserted_id
        return self._to_record(payload)

    async def get_by_id(self, conversation_id: str) -> ConversationRecord | None:
        """Load a conversation by ID or return None when absent/invalid."""
        oid = _parse_object_id(conversation_id)
        if oid is None:
            return None
        doc = await self._collection.find_one({"_id": oid})
        if doc is None:
            return None
        return self._to_record(doc)

    async def list_accessible(
        self,
        user: AuthenticatedUser,
        *,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[ConversationRecord], int]:
        """List conversations readable by `user`, ordered newest-first."""
        query = build_conversation_access_filter(user)
        bounded_limit = max(1, min(limit, 200))
        bounded_skip = max(0, skip)

        total = await self._collection.count_documents(query)
        cursor = (
            self._collection.find(query)
            .sort([("updated_at", DESCENDING), ("_id", DESCENDING)])
            .skip(bounded_skip)
            .limit(bounded_limit)
        )
        docs = await cursor.to_list(length=bounded_limit)
        return [self._to_record(doc) for doc in docs], int(total)

    async def touch_with_expected_version(
        self,
        conversation_id: str,
        *,
        expected_version: int,
        updated_at: datetime,
        personality_version: int | None = None,
    ) -> ConversationRecord:
        """Atomically advance `updated_at` and `version` or raise ConcurrencyError."""
        oid = _parse_object_id(conversation_id)
        if oid is None:
            raise ConversationConcurrencyError("Invalid conversation identifier.")

        set_fields: dict[str, Any] = {"updated_at": updated_at}
        if personality_version is not None:
            set_fields["personality_version"] = int(personality_version)

        updated_doc = await self._collection.find_one_and_update(
            {"_id": oid, "version": expected_version},
            {"$set": set_fields, "$inc": {"version": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if updated_doc is None:
            raise ConversationConcurrencyError(
                "Conversation was modified concurrently. Please retry."
            )
        return self._to_record(updated_doc)

    async def delete_by_id(self, conversation_id: str) -> None:
        """Delete a newly created conversation during compensating rollback."""
        oid = _parse_object_id(conversation_id)
        if oid is None:
            return
        await self._collection.delete_one({"_id": oid})

    async def restore_updated_at(
        self,
        conversation_id: str,
        *,
        expected_version: int,
        previous_updated_at: datetime,
    ) -> None:
        """Best-effort restore of `updated_at` if a turn fails after version bump.

        Intentionally preserves the incremented `version` so concurrent stale
        writers still fail closed with ConversationConcurrencyError.
        Full cross-collection atomicity requires MongoDB Replica Set transactions.
        """
        oid = _parse_object_id(conversation_id)
        if oid is None:
            return
        await self._collection.update_one(
            {"_id": oid, "version": expected_version},
            {"$set": {"updated_at": previous_updated_at}},
        )


class MessageRepository:
    """Async MongoDB data access layer for `messages`."""

    COLLECTION_NAME = "messages"

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._collection = db[self.COLLECTION_NAME]

    @staticmethod
    def _to_record(doc: dict[str, Any]) -> MessageRecord:
        copied = dict(doc)
        doc_id = str(copied.pop("_id"))
        raw_tier = copied.get("epistemic_tier")
        epistemic_tier = EpistemicTier(raw_tier) if raw_tier is not None else None

        citations = [
            CitationRecord(
                document_id=str(c["document_id"]),
                chunk_id=str(c["chunk_id"]),
                title=str(c["title"]),
                visibility_scope=(
                    VisibilityScope(c["visibility_scope"])
                    if c.get("visibility_scope") is not None
                    else None
                ),
                chunk_index=(
                    int(c["chunk_index"])
                    if c.get("chunk_index") is not None
                    else None
                ),
                epistemic_tier=(
                    EpistemicTier(c["epistemic_tier"])
                    if c.get("epistemic_tier") is not None
                    else None
                ),
                verification_status=(
                    VerificationStatus(c["verification_status"])
                    if c.get("verification_status") is not None
                    else None
                ),
                source_origin=(
                    str(c["source_origin"])
                    if c.get("source_origin") is not None
                    else None
                ),
                score=float(c["score"]) if c.get("score") is not None else None,
            )
            for c in copied.get("citations", [])
        ]
        attachments = [
            AttachmentRecord(
                attachment_id=str(a["attachment_id"]),
                filename=str(a["filename"]),
                visibility_scope=VisibilityScope(a["visibility_scope"]),
            )
            for a in copied.get("attachments", [])
        ]

        return MessageRecord(
            id=doc_id,
            conversation_id=str(copied["conversation_id"]),
            user_id=str(copied["user_id"]),
            shared_with_user_ids=[
                str(uid) for uid in copied.get("shared_with_user_ids", [])
            ],
            visibility_scope=VisibilityScope(copied["visibility_scope"]),
            sender=MessageSender(copied["sender"]),
            content=str(copied["content"]),
            epistemic_tier=epistemic_tier,
            citations=citations,
            attachments=attachments,
            created_at=_ensure_utc(copied["created_at"]),
        )

    @staticmethod
    def _apply_artifact_authorization(
        user: AuthenticatedUser,
        record: MessageRecord,
        conversation: ConversationRecord,
    ) -> MessageRecord:
        """Strip any nested citations/attachments exceeding caller permissions."""
        conv_res = conversation.to_access_resource()
        msg_res = record.to_access_resource()

        allowed_citations = [
            citation
            for citation in record.citations
            if can_access_citation(
                user, citation.to_access_resource(), msg_res, conv_res
            )
        ]
        allowed_attachments = [
            AttachmentRecord(
                attachment_id=a.attachment_id,
                filename=a.filename,
                visibility_scope=a.visibility_scope,
            )
            for a in filter_authorized_attachments(user, msg_res, conv_res)
        ]
        return record.model_copy(
            update={
                "citations": allowed_citations,
                "attachments": allowed_attachments,
            }
        )

    async def create_turn_messages(
        self,
        *,
        conversation: ConversationRecord,
        user_content: str,
        assistant_content: str,
        assistant_epistemic_tier: EpistemicTier,
        assistant_citations: list[CitationRecord] | None = None,
        user_created_at: datetime | None = None,
        message_scope: VisibilityScope | None = None,
    ) -> tuple[MessageRecord, MessageRecord]:
        """Persist a USER + TWIN message pair inheriting conversation security fields.

        If persisting the TWIN message fails, the newly inserted USER message is
        rolled back so failed turns never leave partial orphaned history.
        """
        effective_scope = message_scope or conversation.visibility_scope
        if not is_scope_at_least_as_restrictive(
            effective_scope, conversation.visibility_scope
        ):
            raise AuthorizationError(
                "Message visibility_scope cannot be weaker than its parent conversation."
            )

        safe_citations: list[dict[str, Any]] = []
        for citation in assistant_citations or []:
            if citation.visibility_scope is None:
                continue
            if not is_scope_no_more_restrictive(
                citation.visibility_scope, effective_scope
            ):
                continue
            safe_citations.append(citation.model_dump())

        t_user = user_created_at or utc_now_ms()
        t_twin = t_user + timedelta(milliseconds=1)

        base_metadata = {
            "conversation_id": conversation.id,
            "user_id": conversation.user_id,
            "shared_with_user_ids": list(conversation.shared_with_user_ids),
            "visibility_scope": effective_scope.value,
            "citations": [],
            "attachments": [],
        }

        user_payload: dict[str, Any] = {
            **base_metadata,
            "sender": MessageSender.USER.value,
            "content": user_content,
            "epistemic_tier": None,
            "created_at": t_user,
        }
        twin_payload: dict[str, Any] = {
            **base_metadata,
            "sender": MessageSender.TWIN.value,
            "content": assistant_content,
            "epistemic_tier": assistant_epistemic_tier.value,
            "citations": safe_citations,
            "created_at": t_twin,
        }

        user_result = await self._collection.insert_one(user_payload)
        user_payload["_id"] = user_result.inserted_id

        try:
            twin_result = await self._collection.insert_one(twin_payload)
            twin_payload["_id"] = twin_result.inserted_id
        except Exception:
            try:
                await self._collection.delete_one({"_id": user_result.inserted_id})
            except Exception as rollback_exc:  # noqa: BLE001
                logger.error(
                    "Failed to roll back USER message after TWIN insert error: %s",
                    type(rollback_exc).__name__,
                )
            raise

        return self._to_record(user_payload), self._to_record(twin_payload)

    async def delete_by_ids(self, message_ids: list[str]) -> None:
        """Delete specified messages during compensating rollback."""
        object_ids = [oid for mid in message_ids if (oid := _parse_object_id(mid))]
        if not object_ids:
            return
        await self._collection.delete_many({"_id": {"$in": object_ids}})

    @staticmethod
    def _build_scoped_message_query(
        user: AuthenticatedUser,
        conversation: ConversationRecord,
    ) -> dict[str, Any]:
        """Build pre-retrieval MongoDB query enforcing ownership/sharing AND parent scope floor."""
        query = build_message_access_filter(user, conversation_id=conversation.id)
        effective_scopes = [
            scope.value
            for scope in resolve_scopes_for_role(user.role)
            if is_scope_at_least_as_restrictive(scope, conversation.visibility_scope)
        ]
        query["visibility_scope"] = {"$in": effective_scopes}
        return query

    async def list_accessible_messages(
        self,
        user: AuthenticatedUser,
        conversation: ConversationRecord,
        *,
        skip: int = 0,
        limit: int = 100,
    ) -> tuple[list[MessageRecord], int]:
        """Load chronological messages authorized for `user` inside `conversation`."""
        query = self._build_scoped_message_query(user, conversation)
        bounded_limit = max(1, min(limit, 200))
        bounded_skip = max(0, skip)

        total = await self._collection.count_documents(query)
        cursor = (
            self._collection.find(query)
            .sort([("created_at", ASCENDING), ("_id", ASCENDING)])
            .skip(bounded_skip)
            .limit(bounded_limit)
        )
        docs = await cursor.to_list(length=bounded_limit)

        conv_res = conversation.to_access_resource()
        authorized: list[MessageRecord] = []
        for doc in docs:
            record = self._to_record(doc)
            if can_access_message(
                user, record.to_access_resource(), conv_res, ConversationAction.READ
            ):
                authorized.append(
                    self._apply_artifact_authorization(user, record, conversation)
                )
        return authorized, int(total)

    async def list_recent_for_context(
        self,
        user: AuthenticatedUser,
        conversation: ConversationRecord,
        *,
        limit: int,
    ) -> list[MessageRecord]:
        """Return up to `limit` newest authorized messages in chronological order."""
        if limit <= 0:
            return []
        query = self._build_scoped_message_query(user, conversation)
        cursor = (
            self._collection.find(query)
            .sort([("created_at", DESCENDING), ("_id", DESCENDING)])
            .limit(limit)
        )
        docs = await cursor.to_list(length=limit)
        conv_res = conversation.to_access_resource()

        authorized: list[MessageRecord] = []
        for doc in reversed(docs):
            record = self._to_record(doc)
            if can_access_message(
                user, record.to_access_resource(), conv_res, ConversationAction.READ
            ):
                authorized.append(record)
        return authorized
