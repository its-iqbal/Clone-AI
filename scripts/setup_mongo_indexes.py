"""Idempotent MongoDB index setup for `audit_logs`, `users`, and `owner_consent_policies`.

This script does NOT modify MongoDB authentication settings or create DB users.
For production deployments with `--auth` enabled, see the printed least-privilege
role guidance at the end of execution.
"""

import asyncio
import sys
from pathlib import Path
from typing import Any

# Allow running directly from repository root or scripts/.
BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from pymongo import ASCENDING, DESCENDING  # noqa: E402
from pymongo.asynchronous.database import AsyncDatabase  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import db_manager  # noqa: E402


async def ensure_indexes(db: AsyncDatabase[dict[str, Any]]) -> None:
    """Create all required indexes idempotently."""
    audit_logs = db["audit_logs"]
    await audit_logs.create_index([("timestamp", DESCENDING)], name="idx_timestamp_desc")
    await audit_logs.create_index(
        [("actor_user_id", ASCENDING), ("timestamp", DESCENDING)],
        name="idx_actor_timestamp_desc",
    )
    await audit_logs.create_index(
        [("action", ASCENDING), ("outcome", ASCENDING)],
        name="idx_action_outcome",
    )

    users = db["users"]
    await users.create_index(
        [("firebase_uid", ASCENDING)], name="uniq_firebase_uid", unique=True
    )
    await users.create_index([("email", ASCENDING)], name="uniq_email", unique=True)
    await users.create_index([("role", ASCENDING)], name="idx_role")
    # Database-level enforcement of the single-OWNER invariant.
    await users.create_index(
        [("role", ASCENDING)],
        name="uniq_single_owner",
        unique=True,
        partialFilterExpression={"role": "OWNER"},
    )

    consent_policies = db["owner_consent_policies"]
    await consent_policies.create_index(
        [("policy_key", ASCENDING)], name="uniq_policy_key", unique=True
    )


async def setup_indexes() -> None:
    """Connect to MongoDB and verify all indexes."""
    settings = get_settings()
    db_manager.connect(settings)
    try:
        if not await db_manager.ping():
            raise RuntimeError("MongoDB is unreachable. Start MongoDB and retry.")

        await ensure_indexes(db_manager.database)
        print(
            f"Indexes verified on database '{settings.MONGODB_DB_NAME}' "
            "(audit_logs, users [with uniq_single_owner], owner_consent_policies)."
        )
        print(
            "\nProduction DB Role Reminder (Additive Privilege Rule):\n"
            "Do NOT grant database-wide `readWrite` to the app user.\n"
            "Grant collection-level `find`/`insert`/`update`/`remove` on operational\n"
            "collections only, and ONLY `insert` + `find` on `audit_logs`."
        )
    finally:
        await db_manager.close()


if __name__ == "__main__":
    asyncio.run(setup_indexes())
