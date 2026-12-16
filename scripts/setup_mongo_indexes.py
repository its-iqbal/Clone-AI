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

    conversations = db["conversations"]
    await conversations.create_index(
        [
            ("user_id", ASCENDING),
            ("visibility_scope", ASCENDING),
            ("updated_at", DESCENDING),
        ],
        name="idx_conversations_owner_scope_updated",
    )
    await conversations.create_index(
        [("shared_with_user_ids", ASCENDING)],
        name="idx_conversations_shared_with",
    )

    messages = db["messages"]
    await messages.create_index(
        [
            ("conversation_id", ASCENDING),
            ("user_id", ASCENDING),
            ("visibility_scope", ASCENDING),
            ("created_at", ASCENDING),
        ],
        name="idx_messages_conv_owner_scope_created",
    )

    personality_profiles = db["personality_profiles"]
    await personality_profiles.create_index(
        [("version", ASCENDING)],
        name="uniq_personality_version",
        unique=True,
    )
    # `personality_state` enforces the singleton `_id='active_personality_pointer'`
    # via MongoDB's built-in unique `_id_` index; touch collection safely on setup.
    _ = db["personality_state"]

    document_chunks = db["document_chunks"]
    await document_chunks.create_index(
        [("document_id", ASCENDING), ("chunk_index", ASCENDING)],
        name="uniq_chunk_doc_index",
        unique=True,
    )
    await document_chunks.create_index(
        [("visibility_scope", ASCENDING), ("document_id", ASCENDING)],
        name="idx_chunks_scope_doc",
    )
    await document_chunks.create_index(
        [
            ("embedding_model", ASCENDING),
            ("embedding_model_version", ASCENDING),
            ("embedding_dimensions", ASCENDING),
            ("visibility_scope", ASCENDING),
        ],
        name="idx_chunks_model_ver_dim_scope",
    )
    await document_chunks.create_index(
        [
            ("embedding_model", ASCENDING),
            ("embedding_model_version", ASCENDING),
            ("embedding_dimensions", ASCENDING),
            ("created_at", DESCENDING),
            ("_id", DESCENDING),
            ("visibility_scope", ASCENDING),
        ],
        name="idx_chunks_model_ver_dim_created_scope",
    )

    documents = db["documents"]
    await documents.create_index(
        [("file_hash", ASCENDING)],
        name="uniq_document_file_hash",
        unique=True,
    )
    await documents.create_index(
        [
            ("visibility_scope", ASCENDING),
            ("ingestion_status", ASCENDING),
            ("updated_at", DESCENDING),
        ],
        name="idx_documents_scope_status_updated",
    )
    await documents.create_index(
        [("verification_status", ASCENDING), ("updated_at", DESCENDING)],
        name="idx_documents_verification_status",
    )
    await documents.create_index(
        [("source_type", ASCENDING), ("created_at", DESCENDING)],
        name="idx_documents_source_type_created",
    )
    await documents.create_index(
        [("tags", ASCENDING)],
        name="idx_documents_tags",
    )

    document_contents = db["document_contents"]
    await document_contents.create_index(
        [("document_id", ASCENDING)],
        name="uniq_doc_contents_document_id",
        unique=True,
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
            "(audit_logs, users [with uniq_single_owner], owner_consent_policies, "
            "conversations, messages, personality_profiles [with uniq_personality_version], "
            "personality_state [singleton _id pointer], "
            "document_chunks [with uniq_chunk_doc_index, idx_chunks_scope_doc, idx_chunks_model_ver_dim_scope, idx_chunks_model_ver_dim_created_scope], "
            "documents [with uniq_document_file_hash, idx_documents_scope_status_updated, idx_documents_verification_status, idx_documents_source_type_created, idx_documents_tags], "
            "document_contents [with uniq_doc_contents_document_id])."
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
