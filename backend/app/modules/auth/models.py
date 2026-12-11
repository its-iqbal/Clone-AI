"""Pydantic models for Firebase identity verification, MongoDB users, and HTTP APIs."""

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.permissions.models import Role, VisibilityScope


class VerifiedFirebaseToken(BaseModel):
    """Identity claims extracted from a verified Firebase ID token.

    Note: Custom role/scope claims on tokens are intentionally ignored;
    authorization is resolved exclusively from MongoDB `users`.
    """

    uid: str
    email: str | None = None
    email_verified: bool = False
    display_name: str | None = None


class FirebaseUserSummary(BaseModel):
    """Verified Firebase Auth user record returned during bootstrap."""

    uid: str
    email: str
    display_name: str
    disabled: bool = False


class UserCreate(BaseModel):
    """Server-side payload for provisioning a new application user.

    `allowed_scopes` is accepted for schema compatibility only and is ignored:
    effective scopes are always derived from `role` on the server.
    """

    firebase_uid: str
    email: str
    display_name: str
    role: Role
    allowed_scopes: list[VisibilityScope] = Field(default_factory=list)
    can_access_cloned_voice: bool = False
    can_access_avatar: bool = False
    is_active: bool = True


class UserRecord(UserCreate):
    """Persisted MongoDB `users` document.

    When loaded through `UserRepository`, `allowed_scopes` always holds the
    role-derived effective scopes, never the raw stored value.
    """

    id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    last_login_at: datetime | None = None


class AuthenticatedUser(BaseModel):
    """Immutable request-scoped identity with server-derived authorization."""

    model_config = ConfigDict(frozen=True)

    id: str
    firebase_uid: str
    email: str
    display_name: str
    role: Role
    allowed_scopes: tuple[VisibilityScope, ...]
    can_access_cloned_voice: bool = False
    can_access_avatar: bool = False


class UserProfileResponse(BaseModel):
    """Safe user profile exposed over HTTP (omits firebase_uid and secrets)."""

    id: str
    email: str
    display_name: str
    role: Role
    allowed_scopes: list[VisibilityScope]
    can_access_cloned_voice: bool
    can_access_avatar: bool
    is_active: bool
    created_at: datetime | None = None
    last_login_at: datetime | None = None


class UserListResponse(BaseModel):
    """Paginated list of safe user profiles for OWNER management."""

    items: list[UserProfileResponse]
    total: int
    limit: int
    skip: int


class ProvisionUserRequest(BaseModel):
    """OWNER-only payload for invitation-only user provisioning."""

    model_config = ConfigDict(extra="forbid")

    firebase_uid: str = Field(min_length=1, max_length=128)
    email: str = Field(min_length=3, max_length=254)
    display_name: str = Field(min_length=1, max_length=120)
    role: Role
    can_access_cloned_voice: bool = False
    can_access_avatar: bool = False
    is_active: bool = True

    @field_validator("firebase_uid", "display_name")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank strings."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Value must not be blank.")
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, value: str) -> str:
        """Normalize email and require a basic local@domain.tld structure."""
        cleaned = value.strip().lower()
        local, sep, domain = cleaned.partition("@")
        if not sep or not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
            raise ValueError("Invalid email address format.")
        return cleaned


class UpdateUserProfileRequest(BaseModel):
    """OWNER-only payload for updating permitted non-authorization user fields."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    can_access_cloned_voice: bool | None = None
    can_access_avatar: bool | None = None

    @field_validator("display_name")
    @classmethod
    def strip_optional_name(cls, value: str | None) -> str | None:
        """Trim display_name when supplied and reject blank strings."""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("display_name must not be blank.")
        return cleaned


class UpdateUserStatusRequest(BaseModel):
    """OWNER-only payload for activating or deactivating a non-owner user."""

    model_config = ConfigDict(extra="forbid")

    is_active: bool


class UpdateUserRoleRequest(BaseModel):
    """OWNER-only payload for changing a non-owner user's role."""

    model_config = ConfigDict(extra="forbid")

    role: Role
