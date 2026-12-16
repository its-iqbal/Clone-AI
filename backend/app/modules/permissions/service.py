"""Server-side RBAC, visibility-scope, and conversation ownership/sharing checks.

All authorization decisions are enforced deterministically on the server from
the authenticated user's MongoDB-backed role and explicit resource ownership/sharing
fields—never from client-supplied claims or AI model outputs.
"""

from collections.abc import Collection, Mapping
from typing import Any

from app.modules.auth.models import AuthenticatedUser
from app.modules.permissions.models import (
    SCOPE_RANK,
    AttachmentAccessResource,
    CitationAccessResource,
    ConversationAccessResource,
    ConversationAction,
    MessageAccessResource,
    Role,
    VisibilityScope,
    resolve_scopes_for_role,
)


class AuthorizationError(Exception):
    """Raised when an authenticated user lacks required role, scope, or ownership."""


# Server-managed fields that clients must never mutate directly.
PROTECTED_MUTATION_FIELDS: frozenset[str] = frozenset(
    {
        "user_id",
        "owner_user_id",
        "shared_with_user_ids",
        "role",
        "allowed_scopes",
    }
)


def get_effective_scopes(user: AuthenticatedUser | None) -> frozenset[VisibilityScope]:
    """Return effective scopes derived strictly from the user's server-side role."""
    if user is None:
        return frozenset()
    return frozenset(resolve_scopes_for_role(user.role))


def has_role(user: AuthenticatedUser | None, allowed_roles: Collection[Role]) -> bool:
    """Return True only if user is present and holds one of `allowed_roles`."""
    if user is None or not allowed_roles:
        return False
    return user.role in allowed_roles


def can_access_scope(
    user: AuthenticatedUser | None, scope: VisibilityScope | str
) -> bool:
    """Return True only if `user` is permitted to access `scope`."""
    if user is None:
        return False
    try:
        parsed_scope = (
            scope if isinstance(scope, VisibilityScope) else VisibilityScope(scope)
        )
    except ValueError:
        return False
    return parsed_scope in get_effective_scopes(user)


def assert_scope_access(
    user: AuthenticatedUser | None, scope: VisibilityScope | str
) -> None:
    """Raise AuthorizationError if `user` cannot access `scope`."""
    if not can_access_scope(user, scope):
        raise AuthorizationError("Insufficient visibility scope permissions.")


def is_scope_at_least_as_restrictive(
    child_scope: VisibilityScope, parent_scope: VisibilityScope
) -> bool:
    """Return True if `child_scope` is equal to or stricter than `parent_scope`."""
    return SCOPE_RANK[child_scope] >= SCOPE_RANK[parent_scope]


def is_scope_no_more_restrictive(
    source_scope: VisibilityScope, container_scope: VisibilityScope
) -> bool:
    """Return True if `source_scope` is no stricter than `container_scope`."""
    return SCOPE_RANK[source_scope] <= SCOPE_RANK[container_scope]


def reject_protected_field_updates(payload: Mapping[str, Any]) -> None:
    """Reject client payloads attempting to alter ownership, sharing, role, or scopes."""
    forbidden = PROTECTED_MUTATION_FIELDS.intersection(payload.keys())
    if forbidden:
        raise AuthorizationError(
            "Cannot modify server-managed ownership, sharing, role, or scope fields."
        )


def can_access_conversation(
    user: AuthenticatedUser | None,
    conversation: ConversationAccessResource,
    action: ConversationAction = ConversationAction.READ,
) -> bool:
    """Evaluate conversation access using scope AND ownership/sharing rules.

    - Fail closed on missing user or `CHANGE_OWNERSHIP`.
    - Matching `visibility_scope` alone NEVER grants access to another user's
      conversation.
    - Non-owner shared recipients have READ access only (within allowed scopes).
    """
    if user is None or action == ConversationAction.CHANGE_OWNERSHIP:
        return False
    if not can_access_scope(user, conversation.visibility_scope):
        return False
    if user.role == Role.OWNER:
        return True

    is_owner = conversation.user_id == user.id
    if action == ConversationAction.READ:
        is_shared = user.id in conversation.shared_with_user_ids
        return is_owner or is_shared

    # WRITE, DELETE, MANAGE_SHARING require conversation ownership.
    return is_owner


def can_modify_conversation_sharing(
    actor: AuthenticatedUser | None,
    conversation: ConversationAccessResource,
    target_user_id: str,
) -> bool:
    """Return True only if `actor` may update sharing for `target_user_id`."""
    if actor is None or not target_user_id.strip():
        return False
    if not can_access_conversation(
        actor, conversation, ConversationAction.MANAGE_SHARING
    ):
        return False
    # Explicitly prevent non-owners from adding themselves to another's conversation.
    if actor.role != Role.OWNER and actor.id != conversation.user_id:
        return False
    return True


def can_access_message(
    user: AuthenticatedUser | None,
    message: MessageAccessResource,
    parent_conversation: ConversationAccessResource | None = None,
    action: ConversationAction = ConversationAction.READ,
) -> bool:
    """Enforce message-level scope, ownership/sharing, and parent invariants."""
    if user is None or action == ConversationAction.CHANGE_OWNERSHIP:
        return False
    if not can_access_scope(user, message.visibility_scope):
        return False

    if parent_conversation is not None:
        if message.conversation_id != parent_conversation.id:
            return False
        if not can_access_conversation(user, parent_conversation, action):
            return False
        if not is_scope_at_least_as_restrictive(
            message.visibility_scope, parent_conversation.visibility_scope
        ):
            return False

    if user.role == Role.OWNER:
        return True

    is_owner = message.user_id == user.id
    if action == ConversationAction.READ:
        is_shared = user.id in message.shared_with_user_ids
        return is_owner or is_shared

    return is_owner


def can_access_citation(
    user: AuthenticatedUser | None,
    citation: CitationAccessResource,
    message: MessageAccessResource,
    parent_conversation: ConversationAccessResource | None = None,
) -> bool:
    """Return True only if user may read the message and citation is permitted."""
    if not can_access_message(
        user, message, parent_conversation, ConversationAction.READ
    ):
        return False
    if citation.visibility_scope is not None:
        if not can_access_scope(user, citation.visibility_scope):
            return False
        if not is_scope_no_more_restrictive(
            citation.visibility_scope, message.visibility_scope
        ):
            return False
    return True


def can_access_attachment(
    user: AuthenticatedUser | None,
    attachment: AttachmentAccessResource,
    message: MessageAccessResource,
    parent_conversation: ConversationAccessResource | None = None,
) -> bool:
    """Return True only if user may read both the message and attachment scope."""
    if not can_access_message(
        user, message, parent_conversation, ConversationAction.READ
    ):
        return False
    if not can_access_scope(user, attachment.visibility_scope):
        return False
    if not is_scope_at_least_as_restrictive(
        attachment.visibility_scope, message.visibility_scope
    ):
        return False
    return True


def filter_authorized_citations(
    user: AuthenticatedUser | None,
    message: MessageAccessResource,
    parent_conversation: ConversationAccessResource | None = None,
) -> list[CitationAccessResource]:
    """Return only citations authorized for `user`."""
    return [
        citation
        for citation in message.citations
        if can_access_citation(user, citation, message, parent_conversation)
    ]


def filter_authorized_attachments(
    user: AuthenticatedUser | None,
    message: MessageAccessResource,
    parent_conversation: ConversationAccessResource | None = None,
) -> list[AttachmentAccessResource]:
    """Return only attachments authorized for `user`."""
    return [
        attachment
        for attachment in message.attachments
        if can_access_attachment(user, attachment, message, parent_conversation)
    ]


def build_scope_filter(user: AuthenticatedUser) -> dict[str, Any]:
    """Build a pre-retrieval MongoDB `visibility_scope` filter from `user.role`."""
    allowed = [scope.value for scope in resolve_scopes_for_role(user.role)]
    return {"visibility_scope": {"$in": allowed}}


def build_conversation_access_filter(user: AuthenticatedUser) -> dict[str, Any]:
    """Build a pre-retrieval MongoDB filter enforcing scope AND ownership/sharing."""
    query: dict[str, Any] = build_scope_filter(user)
    if user.role != Role.OWNER:
        query["$or"] = [
            {"user_id": user.id},
            {"shared_with_user_ids": user.id},
        ]
    return query


def build_message_access_filter(
    user: AuthenticatedUser, conversation_id: str | None = None
) -> dict[str, Any]:
    """Build a pre-retrieval MongoDB filter for messages enforcing scope & sharing."""
    query: dict[str, Any] = build_scope_filter(user)
    if conversation_id is not None:
        query["conversation_id"] = conversation_id
    if user.role != Role.OWNER:
        query["$or"] = [
            {"user_id": user.id},
            {"shared_with_user_ids": user.id},
        ]
    return query
