"""Reusable FastAPI RBAC and visibility-scope dependencies."""

from fastapi import Depends, HTTPException, status

from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import AuthenticatedUser
from app.modules.permissions.models import Role, VisibilityScope
from app.modules.permissions.service import can_access_scope, has_role


def require_roles(*allowed_roles: Role):
    """Create a FastAPI dependency that enforces server-side RBAC roles."""
    if not allowed_roles:
        raise ValueError("require_roles requires at least one role.")

    roles_tuple = tuple(allowed_roles)

    async def _role_guard(
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> AuthenticatedUser:
        if not has_role(current_user, roles_tuple):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions.",
            )
        return current_user

    return _role_guard


def require_scopes(*required_scopes: VisibilityScope):
    """Create a FastAPI dependency that enforces server-side visibility scopes."""
    if not required_scopes:
        raise ValueError("require_scopes requires at least one visibility scope.")

    scopes_tuple = tuple(required_scopes)

    async def _scope_guard(
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> AuthenticatedUser:
        if any(not can_access_scope(current_user, scope) for scope in scopes_tuple):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient visibility scope permissions.",
            )
        return current_user

    return _scope_guard


require_audit_read_access = require_roles(Role.OWNER, Role.REVIEWER)
