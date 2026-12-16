"""Domain models, strict request DTOs, and response schemas for AI chat."""

from datetime import datetime
from enum import StrEnum

from bson import ObjectId
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.auth.models import AuthenticatedUser
from app.modules.permissions.models import (
    AttachmentAccessResource,
    CitationAccessResource,
    ConversationAccessResource,
    MessageAccessResource,
    Role,
    VerificationStatus,
    VisibilityScope,
)


class EpistemicTier(StrEnum):
    """Epistemic classification attached to AI Twin statements and responses."""

    VERIFIED_FACT = "VERIFIED_FACT"
    EXPLICIT_OPINION = "EXPLICIT_OPINION"
    AI_INFERENCE = "AI_INFERENCE"
    MIXED = "MIXED"


class MessageSender(StrEnum):
    """Canonical author of a persisted chat message."""

    USER = "USER"
    TWIN = "TWIN"
    SYSTEM = "SYSTEM"


class ConversationChannel(StrEnum):
    """Interaction channel on which a conversation occurs."""

    TEXT = "TEXT"
    VOICE = "VOICE"
    AVATAR = "AVATAR"


class CitationRecord(BaseModel):
    """Document/chunk citation attached to a message."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    document_id: str
    chunk_id: str
    title: str
    visibility_scope: VisibilityScope | None = None
    chunk_index: int | None = None
    epistemic_tier: EpistemicTier | None = None
    verification_status: VerificationStatus | None = None
    source_origin: str | None = None
    score: float | None = None

    def to_access_resource(self) -> CitationAccessResource:
        """Convert to permissions-layer CitationAccessResource."""
        return CitationAccessResource(
            document_id=self.document_id,
            chunk_id=self.chunk_id,
            title=self.title,
            visibility_scope=self.visibility_scope,
        )


class AttachmentRecord(BaseModel):
    """File attachment metadata carried on a message."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    attachment_id: str
    filename: str
    visibility_scope: VisibilityScope

    def to_access_resource(self) -> AttachmentAccessResource:
        """Convert to permissions-layer AttachmentAccessResource."""
        return AttachmentAccessResource(
            attachment_id=self.attachment_id,
            filename=self.filename,
            visibility_scope=self.visibility_scope,
        )


class ConversationRecord(BaseModel):
    """Server-side representation of a MongoDB `conversations` document."""

    id: str
    user_id: str
    shared_with_user_ids: list[str] = Field(default_factory=list)
    title: str
    channel: ConversationChannel = ConversationChannel.TEXT
    visibility_scope: VisibilityScope
    personality_version: int = 0
    version: int = 1
    created_at: datetime
    updated_at: datetime

    def to_access_resource(self) -> ConversationAccessResource:
        """Convert to permissions-layer ConversationAccessResource."""
        return ConversationAccessResource(
            id=self.id,
            user_id=self.user_id,
            shared_with_user_ids=tuple(self.shared_with_user_ids),
            visibility_scope=self.visibility_scope,
        )


class MessageRecord(BaseModel):
    """Server-side representation of a MongoDB `messages` document."""

    id: str
    conversation_id: str
    user_id: str
    shared_with_user_ids: list[str] = Field(default_factory=list)
    visibility_scope: VisibilityScope
    sender: MessageSender
    content: str
    epistemic_tier: EpistemicTier | None = None
    citations: list[CitationRecord] = Field(default_factory=list)
    attachments: list[AttachmentRecord] = Field(default_factory=list)
    created_at: datetime

    def to_access_resource(self) -> MessageAccessResource:
        """Convert to permissions-layer MessageAccessResource."""
        return MessageAccessResource(
            id=self.id,
            conversation_id=self.conversation_id,
            user_id=self.user_id,
            shared_with_user_ids=tuple(self.shared_with_user_ids),
            visibility_scope=self.visibility_scope,
            citations=tuple(c.to_access_resource() for c in self.citations),
            attachments=tuple(a.to_access_resource() for a in self.attachments),
        )


class ChatRequest(BaseModel):
    """Strict input payload for POST /api/v1/chat.

    Rejects unknown or server-managed fields (`role`, `allowed_scopes`,
    `user_id`, `shared_with_user_ids`, `epistemic_tier`, etc.) via `extra='forbid'`.
    """

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=120)
    visibility_scope: VisibilityScope | None = None

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        """Strip outer whitespace and reject empty messages."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message must not be empty.")
        return cleaned

    @field_validator("conversation_id")
    @classmethod
    def validate_conversation_id(cls, value: str | None) -> str | None:
        """Strip whitespace and require a valid 24-character hex ObjectId string."""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("conversation_id must not be blank.")
        if not ObjectId.is_valid(cleaned):
            raise ValueError(
                "conversation_id must be a valid 24-character hex identifier."
            )
        return cleaned

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str | None) -> str | None:
        """Strip whitespace and collapse blank titles to None."""
        if value is None:
            return None
        cleaned = " ".join(value.split())
        return cleaned or None


class ConversationSummaryResponse(BaseModel):
    """Safe API projection of a conversation."""

    id: str
    user_id: str
    shared_with_user_ids: list[str]
    title: str
    channel: ConversationChannel
    visibility_scope: VisibilityScope
    personality_version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_record(
        cls,
        record: ConversationRecord,
        *,
        viewer: AuthenticatedUser | None = None,
    ) -> "ConversationSummaryResponse":
        """Map an internal ConversationRecord to its HTTP response schema.

        Full `shared_with_user_ids` is exposed only to OWNER and the conversation's
        owner so shared recipients cannot enumerate other recipients' user IDs.
        """
        can_view_recipients = viewer is not None and (
            viewer.role == Role.OWNER or viewer.id == record.user_id
        )
        visible_shared_ids = (
            list(record.shared_with_user_ids) if can_view_recipients else []
        )
        return cls(
            id=record.id,
            user_id=record.user_id,
            shared_with_user_ids=visible_shared_ids,
            title=record.title,
            channel=record.channel,
            visibility_scope=record.visibility_scope,
            personality_version=record.personality_version,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


class MessageResponse(BaseModel):
    """Safe API projection of a single message."""

    id: str
    conversation_id: str
    user_id: str
    visibility_scope: VisibilityScope
    sender: MessageSender
    content: str
    epistemic_tier: EpistemicTier | None = None
    citations: list[CitationRecord] = Field(default_factory=list)
    attachments: list[AttachmentRecord] = Field(default_factory=list)
    created_at: datetime

    @classmethod
    def from_record(cls, record: MessageRecord) -> "MessageResponse":
        """Map an internal MessageRecord to its HTTP response schema."""
        return cls(
            id=record.id,
            conversation_id=record.conversation_id,
            user_id=record.user_id,
            visibility_scope=record.visibility_scope,
            sender=record.sender,
            content=record.content,
            epistemic_tier=record.epistemic_tier,
            citations=list(record.citations),
            attachments=list(record.attachments),
            created_at=record.created_at,
        )


class ChatResponse(BaseModel):
    """Response returned by POST /api/v1/chat."""

    conversation: ConversationSummaryResponse
    user_message: MessageResponse
    assistant_message: MessageResponse
    model: str


class ConversationListResponse(BaseModel):
    """Paginated list of authorized conversations."""

    items: list[ConversationSummaryResponse]
    total: int
    limit: int
    skip: int


class MessageListResponse(BaseModel):
    """Paginated chronological message history for an authorized conversation."""

    conversation: ConversationSummaryResponse
    items: list[MessageResponse]
    total: int
    limit: int
    skip: int
