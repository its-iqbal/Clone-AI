# Database Design — IQBAL AI (MongoDB 8.2.3)

**Document Version:** 1.1  
**Status:** Refined — Pending Owner Review  
**Database Engine:** MongoDB 8.2.3 Community Edition (`iqbal_ai` database)  
**Python Driver:** `pymongo>=4.14` (`4.20.2` verified) using native `pymongo.AsyncMongoClient`

---

## 1. Design Principles

1. **Server-Side Pre-Filter Schemas:** Every collection holding personal data (`documents`, `document_chunks`, `memories`, `conversations`, `messages`) includes a `visibility_scope` field (`PUBLIC`, `TRUSTED`, `PRIVATE`, `CONFIDENTIAL`) and is indexed on it.
2. **Epistemic Accountability & Provenance:** Knowledge chunks and memories store `epistemic_tier` (`VERIFIED_FACT`, `EXPLICIT_OPINION`, `AI_INFERENCE`) and source provenance. Approving a memory (`approval_status = "APPROVED"`) makes it retrievable **without** automatically promoting `AI_INFERENCE` to `VERIFIED_FACT`.
3. **Configurable Embedding Metadata:** Each chunk records `embedding_model`, `embedding_model_version`, and `embedding_dimensions` from runtime config—never hardcoded to an outdated model identifier.
4. **Database-Enforced Audit Immutability:** `audit_logs` is protected by both application-level append-only rules and restrictive MongoDB user permissions (`insert` and `find` only; `update` and `remove` denied).

---

## 2. Entity-Relationship Overview

```mermaid
erDiagram
    USERS ||--o{ CONVERSATIONS : starts
    USERS ||--o{ AUDIT_LOGS : triggers
    USERS ||--o{ AGENT_APPROVALS : requests
    OWNER_CONSENT_POLICIES ||--o{ USERS : gates_likeness_access
    DOCUMENTS ||--o{ DOCUMENT_CHUNKS : splits_into
    CONVERSATIONS ||--o{ MESSAGES : contains
    CONVERSATIONS ||--o{ MEMORIES : extracts_candidate
    PERSONALITY_PROFILES ||--o{ CONVERSATIONS : guides
```

---

## 3. Collection Schemas & Indexes

### 3.1 `users`
Stores authenticated identities, server-resolved RBAC roles, allowed scopes, and **per-user feature permissions** (distinct from global owner consent).

```json
{
  "_id": "ObjectId",
  "firebase_uid": "string (unique)",
  "email": "string (unique)",
  "display_name": "string",
  "role": "OWNER | TRUSTED | GUEST | REVIEWER",
  "allowed_scopes": ["PUBLIC", "TRUSTED"],
  "can_access_cloned_voice": false,
  "can_access_avatar": false,
  "is_active": true,
  "created_at": "ISODate",
  "updated_at": "ISODate",
  "last_login_at": "ISODate"
}
```
- **Indexes:** `{ "firebase_uid": 1 }` (unique), `{ "email": 1 }` (unique), `{ "role": 1 }`.

---

### 3.2 `owner_consent_policies`
Stores **system-level owner consent** for Iqbal's cloned voice and visual avatar likeness. Both global owner consent *and* the requesting user's per-user permission (`can_access_cloned_voice` / `can_access_avatar`) must be `true` before likeness features can be used.

```json
{
  "_id": "ObjectId",
  "policy_key": "default_owner_likeness_policy",
  "owner_voice_clone_consent": false,
  "owner_avatar_consent": false,
  "consent_scope_notes": "Owner consent required before any cloned voice or avatar synthesis.",
  "updated_by": "ObjectId (users._id)",
  "consent_recorded_at": "ISODate",
  "consent_revoked_at": "ISODate (nullable)"
}
```
- **Indexes:** `{ "policy_key": 1 }` (unique).

---

### 3.3 `personality_profiles`
Versioned representation of Iqbal's personality, communication style, and boundaries.

```json
{
  "_id": "ObjectId",
  "version": 1,
  "is_active": true,
  "name": "Iqbal Core Persona v1",
  "core_traits": ["analytical", "curious", "pragmatic", "respectful"],
  "tone_by_role": {
    "OWNER": "direct, collaborative, technical",
    "TRUSTED": "warm, conversational, candid",
    "GUEST": "professional, articulate, helpful"
  },
  "boundaries": [
    "Never invent personal history or credentials.",
    "Never share confidential financial or family details with GUEST/TRUSTED."
  ],
  "style_examples": ["string"],
  "created_by": "ObjectId (users._id)",
  "created_at": "ISODate"
}
```
- **Indexes:** `{ "is_active": 1, "version": -1 }`.

---

### 3.4 `documents`
Metadata for personal files, notes, resumes, and project write-ups ingested into the knowledge base. Uploading a document (even by `OWNER`) preserves provenance but **does not** automatically promote its statements to `VERIFIED_FACT`.

```json
{
  "_id": "ObjectId",
  "title": "string",
  "source_type": "markdown | pdf | text | json | manual_note",
  "source_origin": "string (e.g., owner_upload | third_party_article | project_repo)",
  "file_hash": "string (SHA-256 for deduplication)",
  "visibility_scope": "PUBLIC | TRUSTED | PRIVATE | CONFIDENTIAL",
  "epistemic_tier": "AI_INFERENCE | EXPLICIT_OPINION | VERIFIED_FACT",
  "verification_status": "UNVERIFIED | OWNER_CONFIRMED | INDEPENDENTLY_VERIFIED",
  "tags": ["architecture", "career"],
  "ingestion_status": "PENDING | INDEXED | FAILED",
  "chunk_count": 12,
  "uploaded_by": "ObjectId (users._id)",
  "confirmed_by": "ObjectId (nullable)",
  "confirmed_at": "ISODate (nullable)",
  "created_at": "ISODate",
  "updated_at": "ISODate"
}
```
- **Indexes:** `{ "visibility_scope": 1, "ingestion_status": 1 }`, `{ "verification_status": 1 }`, `{ "file_hash": 1 }` (unique), `{ "tags": 1 }`.

---

### 3.5 `document_chunks`
Chunked text and vector embeddings used for RAG retrieval.

```json
{
  "_id": "ObjectId",
  "document_id": "ObjectId (ref: documents._id)",
  "chunk_index": 0,
  "content": "string",
  "visibility_scope": "PUBLIC | TRUSTED | PRIVATE | CONFIDENTIAL",
  "epistemic_tier": "AI_INFERENCE | EXPLICIT_OPINION | VERIFIED_FACT",
  "verification_status": "UNVERIFIED | OWNER_CONFIRMED | INDEPENDENTLY_VERIFIED",
  "embedding": [0.0123, -0.0456, "..."],
  "embedding_model": "string (from settings.EMBEDDING_MODEL)",
  "embedding_model_version": "string (from settings.EMBEDDING_MODEL_VERSION)",
  "embedding_dimensions": 768,
  "token_count": 320,
  "created_at": "ISODate"
}
```
- **Indexes:** `{ "visibility_scope": 1, "document_id": 1 }`, `{ "document_id": 1, "chunk_index": 1 }` (unique), `{ "embedding_model": 1, "embedding_model_version": 1 }`.
- **MongoDB 8.2.3 Community Windows Note:** Local MongoDB Community Edition on Windows does **not** include Atlas `$vectorSearch`. Initial local retrieval queries `{ "visibility_scope": { "$in": allowed_scopes }, "embedding_model": active_model }` and computes cosine similarity via `numpy` (`MongoNumpyVectorStore`). Future production options are **Qdrant** or **MongoDB Atlas Vector Search**.

---

### 3.6 `memories`
Hybrid long-term memory (Episodic & Semantic/Fact memory) using standardized `approval_status` and preserving source provenance.

```json
{
  "_id": "ObjectId",
  "memory_type": "EPISODIC | SEMANTIC",
  "subject": "string (e.g., Iqbal)",
  "predicate": "string (e.g., prefers_editor)",
  "object_or_summary": "string (e.g., Google Antigravity IDE)",
  "visibility_scope": "PUBLIC | TRUSTED | PRIVATE | CONFIDENTIAL",
  "epistemic_tier": "VERIFIED_FACT | EXPLICIT_OPINION | AI_INFERENCE",
  "approval_status": "PENDING_APPROVAL | APPROVED | REJECTED | ARCHIVED",
  "confidence": 0.92,
  "source_provenance": {
    "source_type": "CONVERSATION_EXTRACTION | OWNER_MANUAL | DOCUMENT",
    "source_conversation_id": "ObjectId (nullable)",
    "source_message_id": "ObjectId (nullable)",
    "extracted_at": "ISODate"
  },
  "approved_by": "ObjectId (nullable)",
  "approved_at": "ISODate (nullable)",
  "confirmed_by": "ObjectId (nullable — set only on explicit epistemic promotion)",
  "confirmed_at": "ISODate (nullable)",
  "created_at": "ISODate",
  "updated_at": "ISODate"
}
```
- **Indexes:** `{ "approval_status": 1, "visibility_scope": 1, "memory_type": 1 }`, `{ "subject": 1, "predicate": 1 }`.
- **Epistemic Rule:** Setting `approval_status = "APPROVED"` enables retrieval only; `epistemic_tier` stays `AI_INFERENCE` unless the `OWNER` explicitly confirms promotion to `VERIFIED_FACT` or `EXPLICIT_OPINION` (populating `confirmed_by` and `confirmed_at`).

---

### 3.7 `conversations` & `messages`
Working/session memory and full chat transcripts supporting all four visibility scopes, including `CONFIDENTIAL`, with **independent ownership and sharing enforcement**.

**`conversations`:**
```json
{
  "_id": "ObjectId",
  "user_id": "ObjectId (ref: users._id — conversation owner)",
  "shared_with_user_ids": ["ObjectId (explicitly authorized recipients)"],
  "title": "string",
  "channel": "TEXT | VOICE | AVATAR",
  "visibility_scope": "PUBLIC | TRUSTED | PRIVATE | CONFIDENTIAL",
  "personality_version": 1,
  "created_at": "ISODate",
  "updated_at": "ISODate"
}
```

**`messages`:**
```json
{
  "_id": "ObjectId",
  "conversation_id": "ObjectId (ref: conversations._id)",
  "user_id": "ObjectId (ref: users._id — conversation owner)",
  "shared_with_user_ids": ["ObjectId (inherited/explicitly shared recipients)"],
  "visibility_scope": "PUBLIC | TRUSTED | PRIVATE | CONFIDENTIAL",
  "sender": "USER | TWIN | SYSTEM",
  "content": "string",
  "epistemic_tier": "VERIFIED_FACT | EXPLICIT_OPINION | AI_INFERENCE | MIXED",
  "citations": [
    { "document_id": "ObjectId", "chunk_id": "ObjectId", "title": "string" }
  ],
  "attachments": [
    { "attachment_id": "string", "filename": "string", "visibility_scope": "PUBLIC | TRUSTED | PRIVATE | CONFIDENTIAL" }
  ],
  "created_at": "ISODate"
}
```
- **Ownership, Sharing & Visibility Rules:**
  1. `OWNER` can access conversations according to server-side permissions.
  2. Non-owner users can access **only** conversations where `user_id == current_user.id` OR `current_user.id in shared_with_user_ids` (and `visibility_scope in current_user.allowed_scopes`).
  3. **A matching `visibility_scope` alone never grants access to another user's conversation.**
  4. A message inherits `conversation.visibility_scope` and ownership/sharing at creation time (and may be marked *more* restrictive, never less restrictive). Every query on `messages`, `citations`, `attachments`, and conversation history independently enforces both ownership/sharing and `visibility_scope`.
- **Indexes:** `conversations`: `{ "user_id": 1, "visibility_scope": 1, "updated_at": -1 }`, `{ "shared_with_user_ids": 1 }`; `messages`: `{ "conversation_id": 1, "user_id": 1, "visibility_scope": 1, "created_at": 1 }`.

---

### 3.8 `agent_approvals`
Tamper-resistant Human-in-the-Loop (HITL) approval queue for agent actions.

```json
{
  "_id": "ObjectId",
  "requested_by_user_id": "ObjectId",
  "conversation_id": "ObjectId",
  "tool_name": "string",
  "exact_action": "string (canonical action identifier)",
  "risk_level": "READ_ONLY | LOW_IMPACT_WRITE | SENSITIVE_OR_IRREVERSIBLE",
  "arguments_payload": { "title": "...", "body": "..." },
  "arguments_hash": "string (SHA-256 hex of canonical JSON arguments_payload)",
  "idempotency_key": "UUID string (unique)",
  "status": "PENDING | APPROVED | EXECUTING | REJECTED | EXPIRED | EXECUTED | FAILED",
  "expires_at": "ISODate",
  "reviewed_by": "ObjectId (nullable — must be OWNER for privileged actions)",
  "reviewed_at": "ISODate (nullable)",
  "execution_started_at": "ISODate (nullable)",
  "executed_at": "ISODate (nullable)",
  "execution_result": "string (nullable)",
  "created_at": "ISODate"
}
```
- **Indexes:** `{ "status": 1, "expires_at": 1, "created_at": -1 }`, `{ "idempotency_key": 1 }` (unique), `{ "requested_by_user_id": 1 }`.
- **Atomic Execution Invariant:** Before executing, the runner performs an atomic `find_one_and_update` matching `{"_id": approval_id, "status": "APPROVED", "executed_at": None, "expires_at": {"$gt": now}, "arguments_hash": expected_hash}` and transitioning `status` to `"EXECUTING"` (`execution_started_at = now`). Concurrent requests or retries fail to claim the transition, and modified arguments are never executed.

---

### 3.9 `media_jobs`
Tracks asynchronous Voice TTS/STT and Avatar rendering jobs (initially `MockAvatarProvider`).

```json
{
  "_id": "ObjectId",
  "job_type": "VOICE_TTS | VOICE_STT | AVATAR_RENDER",
  "provider": "mock | elevenlabs | liveportrait_worker",
  "user_id": "ObjectId",
  "voice_clone_used": false,
  "avatar_used": false,
  "status": "QUEUED | PROCESSING | COMPLETED | FAILED",
  "output_uri": "string (nullable)",
  "error_message": "string (nullable)",
  "created_at": "ISODate",
  "completed_at": "ISODate (nullable)"
}
```
- **Indexes:** `{ "user_id": 1, "created_at": -1 }`, `{ "status": 1 }`.

---

### 3.10 `audit_logs`
Append-only security and compliance log.

```json
{
  "_id": "ObjectId",
  "timestamp": "ISODate",
  "correlation_id": "UUID string",
  "actor_user_id": "ObjectId (nullable)",
  "actor_role": "string",
  "action": "AUTH_LOGIN | DOC_UPLOAD | MEMORY_APPROVE | MEMORY_CONFIRM_FACT | VOICE_CLONE_TTS | AVATAR_RENDER | AGENT_APPROVE | AGENT_EXECUTE | PROMPT_INJECTION_BLOCKED | ...",
  "resource_type": "string",
  "resource_id": "string (nullable)",
  "outcome": "SUCCESS | DENIED | ERROR",
  "ip_address": "string (masked or hashed if required)",
  "metadata": { "note": "Sanitized non-sensitive context only" }
}
```
- **Indexes:** `{ "timestamp": -1 }`, `{ "actor_user_id": 1, "timestamp": -1 }`, `{ "action": 1, "outcome": 1 }`.
- **Database-Level Immutability (Additive Privilege Rule):** Because **MongoDB privileges are additive**, the application DB user (`iqbal_app_rw`) must **never** be granted database-wide `readWrite` on `iqbal_ai` (which would inherit `update` and `remove` on `audit_logs`). Instead, `iqbal_app_rw` uses a custom role granting `find`, `insert`, `update`, `remove` **only on named operational collections**, and granting **only `insert` and `find` on `audit_logs`**. Owner-authorized audit-log viewing uses `find` through the backend API without granting `update` or `delete` privileges. Any retention/archival cleanup uses a separate administrative credential outside the web application.

---

## 4. Backup & Recovery Strategy

- **Local Development:** Scheduled or manual `mongodump --db iqbal_ai --out ./backups/<timestamp>` script (gitignored).
- **Production:** Automated daily encrypted snapshots with point-in-time recovery and quarterly restore drills.
- **Data Portability:** JSON/Markdown export utility for personal documents and approved memories.
