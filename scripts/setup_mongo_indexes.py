"""Idempotent MongoDB index setup for Milestone 1.2 (`audit_logs`).

This script does NOT modify MongoDB authentication settings or create DB users.
For production deployments with `--auth` enabled, see the printed least-privilege
role guidance at the end of execution.
"""

import asyncio
import sys
from pathlib import Path

# Allow running directly from repository root or scripts/.
BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from pymongo import ASCENDING, DESCENDING  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import db_manager  # noqa: E402


async def setup_indexes() -> None:
    """Create Milestone 1.2 indexes on `audit_logs` idempotently."""
    settings = get_settings()
    db_manager.connect(settings)
    try:
        if not await db_manager.ping():
            raise RuntimeError("MongoDB is unreachable. Start MongoDB and retry.")

        db = db_manager.database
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
        print(f"Indexes verified on database '{settings.MONGODB_DB_NAME}.audit_logs'.")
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
