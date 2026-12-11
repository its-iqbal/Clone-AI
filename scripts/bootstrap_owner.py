"""One-time administrative bootstrap script for provisioning the sole OWNER.

Usage:
    Set BOOTSTRAP_OWNER_FIREBASE_UID in backend/.env (or environment), then run:
    .\\.venv\\Scripts\\python.exe scripts/bootstrap_owner.py
"""

import asyncio
import logging
import sys
import uuid
from pathlib import Path
from typing import Literal

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings, get_settings  # noqa: E402
from app.core.database import db_manager  # noqa: E402
from app.modules.audit.models import AuditEventCreate  # noqa: E402
from app.modules.audit.service import AuditService  # noqa: E402
from app.modules.auth.firebase import (  # noqa: E402
    FirebaseAccountNotFoundError,
    FirebaseAuthVerifier,
)
from app.modules.auth.models import UserRecord  # noqa: E402
from app.modules.auth.repository import (  # noqa: E402
    OwnerAlreadyExistsError,
    UserRepository,
)

logger = logging.getLogger(__name__)


class BootstrapConfigurationError(Exception):
    """Raised when bootstrap configuration or Firebase account state is invalid."""


class BootstrapAuditError(Exception):
    """Raised when the bootstrap audit log cannot be recorded."""


async def _record_refusal_audit(
    *,
    audit_service: AuditService,
    correlation_id: str,
    reason: str,
    outcome: Literal["DENIED", "ERROR"] = "DENIED",
) -> None:
    """Best-effort refusal audit write (never suppresses the refusal itself)."""
    try:
        await audit_service.record_event(
            AuditEventCreate(
                correlation_id=correlation_id,
                actor_role="BOOTSTRAP",
                action="OWNER_BOOTSTRAP",
                resource_type="user",
                outcome=outcome,
                metadata={
                    "bootstrap_method": "cli_one_time",
                    "reason": reason,
                },
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "Failed to record OWNER_BOOTSTRAP refusal audit (%s): %s",
            reason,
            type(exc).__name__,
        )


async def bootstrap_owner(
    *,
    settings: Settings,
    verifier: FirebaseAuthVerifier,
    user_repo: UserRepository,
    audit_service: AuditService,
    correlation_id: str | None = None,
) -> UserRecord:
    """Provision the first and only OWNER account atomically.

    Fails closed and audits every refusal:
    - Missing BOOTSTRAP_OWNER_FIREBASE_UID
    - Missing database unique partial single-OWNER index
    - Existing OWNER account
    - Missing, invalid, or disabled Firebase account
    - Concurrent bootstrap race rejected by MongoDB unique partial index
    - Failed audit write on success (rolls back the inserted OWNER)
    """
    cid = correlation_id or str(uuid.uuid4())
    bootstrap_uid = settings.BOOTSTRAP_OWNER_FIREBASE_UID.strip()
    if not bootstrap_uid:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            reason="missing_bootstrap_uid",
        )
        raise BootstrapConfigurationError(
            "BOOTSTRAP_OWNER_FIREBASE_UID must be configured to bootstrap OWNER."
        )

    if not await user_repo.has_single_owner_index():
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            reason="missing_single_owner_index",
            outcome="ERROR",
        )
        raise BootstrapConfigurationError(
            "Database unique partial index 'uniq_single_owner' must exist before bootstrap."
        )

    if await user_repo.count_owners() > 0:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            reason="owner_already_exists",
        )
        raise OwnerAlreadyExistsError("An OWNER account already exists.")

    try:
        fb_user = verifier.get_user_by_uid(bootstrap_uid)
    except FirebaseAccountNotFoundError:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            reason="firebase_account_not_found",
        )
        raise
    except (ValueError, RuntimeError):
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            reason="firebase_account_verification_failed",
            outcome="ERROR",
        )
        raise

    if fb_user.disabled:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            reason="firebase_account_disabled",
        )
        raise BootstrapConfigurationError(
            "Configured Firebase account is disabled and cannot be bootstrapped as OWNER."
        )

    try:
        owner = await user_repo.create_owner_atomic(
            firebase_uid=fb_user.uid,
            email=fb_user.email,
            display_name=fb_user.display_name,
        )
    except OwnerAlreadyExistsError:
        await _record_refusal_audit(
            audit_service=audit_service,
            correlation_id=cid,
            reason="concurrent_owner_conflict",
        )
        raise

    # A failed audit write must never silently leave a bootstrapped OWNER behind.
    try:
        await audit_service.record_event(
            AuditEventCreate(
                correlation_id=cid,
                actor_user_id=owner.id,
                actor_role=owner.role.value,
                action="OWNER_BOOTSTRAP",
                resource_type="user",
                resource_id=owner.id,
                outcome="SUCCESS",
                metadata={"bootstrap_method": "cli_one_time"},
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "Failed to record OWNER_BOOTSTRAP success audit; rolling back OWNER: %s",
            type(exc).__name__,
        )
        try:
            await user_repo.delete_owner_for_bootstrap_rollback(owner.id)
        except Exception as rollback_exc:  # noqa: BLE001
            logger.critical(
                "OWNER bootstrap rollback failed after audit error: %s",
                type(rollback_exc).__name__,
            )
        raise BootstrapAuditError(
            "Failed to record OWNER bootstrap audit event; bootstrap was rolled back."
        ) from exc

    return owner


async def main() -> None:
    """CLI entrypoint for one-time OWNER bootstrap."""
    settings = get_settings()
    db_manager.connect(settings)
    try:
        if not await db_manager.ping():
            raise RuntimeError("MongoDB is unreachable. Start MongoDB and retry.")

        # Ensure unique partial index `uniq_single_owner` is present before insert.
        from setup_mongo_indexes import ensure_indexes  # noqa: E402

        await ensure_indexes(db_manager.database)
        verifier = FirebaseAuthVerifier(settings)
        user_repo = UserRepository(db_manager.database)
        audit_service = AuditService(db_manager.database)

        owner = await bootstrap_owner(
            settings=settings,
            verifier=verifier,
            user_repo=user_repo,
            audit_service=audit_service,
        )
        print(f"OWNER provisioned successfully: id={owner.id}, email={owner.email}")
    finally:
        await db_manager.close()


if __name__ == "__main__":
    asyncio.run(main())
