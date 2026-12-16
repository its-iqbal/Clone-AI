"""Server-side RBAC roles, visibility scopes, and access-control resource models."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Role(StrEnum):
    """Canonical application roles resolved strictly on the server."""

    OWNER = "OWNER"
    TRUSTED = "TRUSTED"
    GUEST = "GUEST"
    REVIEWER = "REVIEWER"


class VisibilityScope(StrEnum):
    """Data classification scopes enforced before retrieval."""

    PUBLIC = "PUBLIC"
    TRUSTED = "TRUSTED"
    PRIVATE = "PRIVATE"
    CONFIDENTIAL = "CONFIDENTIAL"


class VerificationStatus(StrEnum):
    """Document/chunk verification status (defaults to UNVERIFIED on upload)."""

    UNVERIFIED = "UNVERIFIED"
    OWNER_CONFIRMED = "OWNER_CONFIRMED"
    INDEPENDENTLY_VERIFIED = "INDEPENDENTLY_VERIFIED"


SCOPE_RANK: dict[VisibilityScope, int] = {
    VisibilityScope.PUBLIC: 0,
    VisibilityScope.TRUSTED: 1,
    VisibilityScope.PRIVATE: 2,
    VisibilityScope.CONFIDENTIAL: 3,
}


class ConversationAction(StrEnum):
    """Actions evaluated against conversation and message ownership rules."""

    READ = "READ"
    WRITE = "WRITE"
    DELETE = "DELETE"
    MANAGE_SHARING = "MANAGE_SHARING"
    CHANGE_OWNERSHIP = "CHANGE_OWNERSHIP"


ROLE_DEFAULT_SCOPES: dict[Role, tuple[VisibilityScope, ...]] = {
    Role.OWNER: (
        VisibilityScope.PUBLIC,
        VisibilityScope.TRUSTED,
        VisibilityScope.PRIVATE,
        VisibilityScope.CONFIDENTIAL,
    ),
    Role.TRUSTED: (
        VisibilityScope.PUBLIC,
        VisibilityScope.TRUSTED,
    ),
    Role.GUEST: (VisibilityScope.PUBLIC,),
    # REVIEWER sees PUBLIC content + sanitized audit logs (never PRIVATE/CONFIDENTIAL).
    Role.REVIEWER: (VisibilityScope.PUBLIC,),
}


def resolve_scopes_for_role(role: Role) -> list[VisibilityScope]:
    """Return canonical server-side visibility scopes for a role."""
    return list(ROLE_DEFAULT_SCOPES[role])


class CitationAccessResource(BaseModel):
    """Access-control view of a message citation."""

    model_config = ConfigDict(frozen=True)

    document_id: str
    chunk_id: str
    title: str
    visibility_scope: VisibilityScope | None = None


class AttachmentAccessResource(BaseModel):
    """Access-control view of a message attachment."""

    model_config = ConfigDict(frozen=True)

    attachment_id: str
    filename: str
    visibility_scope: VisibilityScope


class ConversationAccessResource(BaseModel):
    """Access-control view of a conversation record."""

    model_config = ConfigDict(frozen=True)

    id: str
    user_id: str
    shared_with_user_ids: tuple[str, ...] = ()
    visibility_scope: VisibilityScope


class MessageAccessResource(BaseModel):
    """Access-control view of a message record and its nested artifacts."""

    model_config = ConfigDict(frozen=True)

    id: str
    conversation_id: str
    user_id: str
    shared_with_user_ids: tuple[str, ...] = ()
    visibility_scope: VisibilityScope
    citations: tuple[CitationAccessResource, ...] = ()
    attachments: tuple[AttachmentAccessResource, ...] = ()
