# Security Policy — IQBAL AI

**Document Version:** 1.2
**Status:** Updated for Phase 2 Completion (Milestone 2.6 Hardening)
**Security Posture:** Defense-in-Depth, Least Privilege, Epistemic & Operational Safety

> **Important Disclaimer:** No software system—especially one integrating external AI models and network APIs—can be guaranteed **100% secure**. This policy establishes layered engineering controls to minimize risk, limit blast radius, and ensure full auditability.

---

## 1. Threat Model & Core Risks

| Threat | Description | Primary Mitigation |
| :--- | :--- | :--- |
| **Unauthorized Data Exposure** | A `GUEST` or `TRUSTED` user tricks the AI into revealing `PRIVATE` or `CONFIDENTIAL` personal facts or messages. | **Server-side authorization** + **pre-retrieval scope filtering** across `documents`, `document_chunks`, `memories`, `conversations`, and `messages`. |
| **Privilege / Scope Spoofing & Bootstrap Abuse** | A client sends a forged role/scope header or abuses registration to become `OWNER`. | Server-side resolution from verified Firebase UID + MongoDB `users`; one-time `OWNER` bootstrap locked after first owner exists. |
| **Unauthorized Conversation Access** | A non-owner user reads another user's `PUBLIC`/`TRUSTED` conversation. | Ownership (`user_id`) and explicit sharing (`shared_with_user_ids`) enforced independently of `visibility_scope` across conversations, messages, citations, and attachments. |
| **Prompt Injection (Direct & Indirect)** | Malicious instructions in user chat, uploaded documents, retrieved RAG text, or external content attempt to override rules or trigger tools. | All external/retrieved/uploaded text classified as **untrusted input**; delimiters and Pydantic alone are insufficient, so tool allowlists and authorization are enforced deterministically outside the LLM. |
| **Memory & Document Fact Poisoning** | Uploaded documents or extracted memories are falsely treated as `VERIFIED_FACT`. | Uploaded documents default to `UNVERIFIED` with preserved provenance; extracted memories enter as `PENDING_APPROVAL` (`AI_INFERENCE`). Promotion to `VERIFIED_FACT` requires explicit owner confirmation. |
| **Unauthorized Voice/Avatar Impersonation** | Someone uses Iqbal's cloned voice or avatar without consent or permission. | Two-layer gate: **System-level Owner Consent** (`owner_consent_policies`) + **Per-User Permission** (`users.can_access_*`), plus mandatory audit logging. |
| **Audit Log Tampering** | Compromised app code attempts to erase or alter `audit_logs`. | **Collection-scoped MongoDB RBAC** (no DB-wide `readWrite` because MongoDB privileges are additive); app user has `insert` and `find` only on `audit_logs`. |
| **Secret / API Key Leakage** | Gemini, ElevenLabs, or Firebase keys committed to Git or exposed in frontend bundles. | Backend-only secret usage via `.env` (gitignored) in dev and Secret Manager in prod; zero backend secrets in React/Vite client code. |

---

## 2. Authentication & Server-Side Authorization

1. **Identity Verification:**
   - **Local Development:** Uses **Firebase Authentication Emulator** (`FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099` without protocol scheme).
   - **Production:** Uses **Firebase Authentication**; `FIREBASE_AUTH_EMULATOR_HOST` **must never** be set in production environments (validated at startup).
2. **Secure `OWNER` Bootstrap:**
   - First-owner provisioning uses either a one-time administrative CLI command (`scripts/bootstrap_owner.py`) or an environment-configured `BOOTSTRAP_OWNER_FIREBASE_UID` evaluated **only when zero `OWNER` accounts exist** in `users`.
   - Public registration, client-supplied roles, and ordinary API endpoints **never** create or promote an `OWNER`.
   - Once an `OWNER` exists, the bootstrap path locks permanently; additional owners (if ever needed) require explicit authorization from an existing `OWNER`.
3. **Never Trust Client Authorization Claims:** The backend never accepts `role`, `allowed_scopes`, or `user_id` from request headers, query parameters, or JSON bodies to grant access. All authorization is resolved server-side from the verified JWT UID and MongoDB `users`.
4. **Default-Deny RBAC:** Unrecognized or inactive users cannot access protected endpoints; newly provisioned non-owner accounts default to `GUEST` (`PUBLIC` scope only).
5. **Conversation Ownership, Sharing & Visibility:** `CONFIDENTIAL` conversations and messages are restricted to `OWNER`. Non-owner users can access only their own conversations (`user_id == current_user.id`) or conversations explicitly shared with them (`current_user.id in shared_with_user_ids`). A matching `visibility_scope` **never** independently grants access to another user's conversation. The same rules apply to `messages`, `citations`, `attachments`, and conversation history.
6. **Untrusted Input & Prompt Injection Defense:** User messages, **user-uploaded documents**, **retrieved RAG text**, and external content are all classified as **untrusted input**. Structural delimiters and Pydantic validation reduce ambiguity and bound input shape, but **do not alone prevent prompt injection**. Therefore, tool allowlists, risk gates, and data access authorization are enforced deterministically in Python **independently of model instructions**.
7. **Rate Limiting:** Per-user and per-IP rate limits on `/chat`, `/voice`, and `/avatar` endpoints to prevent abuse and API cost spikes.

---

## 3. Agent Execution & HITL Approval Integrity

1. **Restricted Initial Toolset:** Phase 1–5 initial tools are limited to `knowledge_search` (`READ_ONLY`), `summarize_document` (`READ_ONLY`), and `create_draft` (`LOW_IMPACT_WRITE`). Automatic email sending and irreversible external actions are **prohibited**.
2. **Tamper-Proof Approvals:** Any approval-gated action records `exact_action`, `arguments_payload`, `arguments_hash` (SHA-256 of canonical JSON), `expires_at`, and `idempotency_key`. Only `OWNER` may approve privileged actions.
3. **Atomic Execution Check:** Before running, the executor performs an **atomic database transition** (`APPROVED` → `EXECUTING`) matching:
   - `status == "APPROVED"` and `executed_at is None`
   - Current UTC time `< expires_at`
   - `idempotency_key` not previously executed
   - Recomputed SHA-256 of execution arguments equals `arguments_hash` (modified arguments and concurrent retries are rejected and logged).

---

## 4. Voice Cloning & Avatar Likeness Controls

1. **Owner Consent vs. User Permission:**
   - **Owner Consent (`owner_consent_policies`):** Global switch controlled solely by `OWNER` authorizing whether the system may use Iqbal's cloned voice or avatar at all.
   - **User Permission (`users.can_access_cloned_voice`, `users.can_access_avatar`):** Per-user grant determining whether a specific authenticated user may invoke those features.
2. **Revocation:** Revoking global owner consent immediately blocks all cloned voice and avatar generation across all users.

---

## 5. Secrets & Credential Management

- **Never commit `.env` files, service account JSON files, or API keys to Git.**
- Provide `.env.example` with placeholder variable names only.
- **Local Development:** Store keys in `backend/.env` loaded via `pydantic-settings`.
- **Production:** Use a managed secrets store with 90-day key rotation.
- **Frontend Rule:** Only public Firebase Web Config values may exist in `frontend/`. Never place Gemini, ElevenLabs, or MongoDB credentials in `frontend/`.

---

## 6. Audit Logging & Database Permissions

Every security-relevant event writes an immutable record to `audit_logs` with `correlation_id`, `actor_user_id`, `action`, `outcome`, and `timestamp`:
- Authentication events (success, failure, token rejection)
- Role, scope, or likeness consent/permission changes
- Document uploads, scope changes, and deletions
- Memory approvals (`MEMORY_APPROVE`) and explicit epistemic confirmations (`MEMORY_CONFIRM_FACT`)
- Cloned-voice TTS and avatar render jobs
- Agent approval requests, approvals, rejections, hash mismatches, and executions
- Suspected prompt-injection or unauthorized scope access attempts

**Database Enforcement (Additive Privilege Rule):** Because MongoDB privileges are additive, the FastAPI backend account (`iqbal_app_rw`) must **never** receive database-wide `readWrite` (which would inherit `update` and `remove` on `audit_logs`). Instead, `iqbal_app_rw` receives collection-level `find`/`insert`/`update`/`remove` on operational collections only, and **only `insert` and `find` on `audit_logs`**. Owner-authorized audit-log viewing uses `find` via the API without granting `update` or `delete` privileges.

---

## 7. Incident Response & Recovery

1. **API Key Compromise:** Revoke key at provider, rotate `.env`/Secret Manager, and inspect `audit_logs`.
2. **Account Compromise:** Set `users.is_active = false` and revoke Firebase refresh tokens via `firebase-admin`.
3. **Data Loss / Corruption:** Restore from the latest verified `mongodump` / cloud snapshot and verify indexes.

---

## 8. Phase 2 Implemented Controls, Known Limitations & Production Deployment Blockers

### Implemented Controls (Through Milestone 2.6)
- Server-side Firebase JWT verification + invitation-only MongoDB `users` lookup (no auto-provisioning; disabled accounts rejected) + single-`OWNER` unique partial index.
- Role-derived scopes resolved exclusively server-side; immutable conversation `visibility_scope`, `CONFIDENTIAL` `OWNER`-isolation, and live parent-document re-verification stripping historical citations when a cited document is tightened or deleted.
- Fail-closed RAG metadata synchronization with strict chunk quarantine, explicit `OWNER` verification gate (`UNVERIFIED` -> `AI_INFERENCE` only), untrusted-input tag sanitization, and sanitized 422 validation errors (omitting raw rejected `input`).
- Defensive HTTP response headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on non-health API endpoints, `Strict-Transport-Security` when `APP_ENV=production`).
- Frontend `OWNER`-only route enforcement on `/knowledge` & `/users`, read-only `TRUSTED` projection on `/personality`, `401` single-refresh retry restricted to idempotent `GET` requests, and account-switch state isolation.

### Known Limitations & Production Deployment Blockers
Passing local automated tests and Firebase Emulator browser tests does **not** certify production readiness. The following blockers must be completed before deploying to production:
1. **MongoDB Auth & Least-Privilege Roles:** Local development runs standalone MongoDB without `--auth`; production must enable authentication and provision a collection-scoped `iqbal_app_rw` user denying `update`/`remove` on `audit_logs`.
2. **Replica Set for Multi-Document Transactions:** Standalone MongoDB lacks multi-document ACID transactions across `conversations`/`messages` and `documents`/`document_chunks`; production requires a MongoDB Replica Set (or Atlas cluster).
3. **Distributed Rate Limiting & Turn Locks:** `InMemoryUserRateLimiter`, `ConversationTurnGuard`, `DocumentOperationGuard`, and `PersonalityOperationGuard` are process-local in Python memory and will not coordinate across multiple Uvicorn workers/instances (requires Redis or distributed locking before horizontal scaling).
4. **Reverse Proxy, TLS & Network Security:** HTTPS termination, strict ingress firewalling, trusted proxy headers, and `APP_ENV=production` validation (`CORS_ALLOWED_ORIGINS`, `FIREBASE_PROJECT_ID`, secret manager injection) must be configured in deployment infrastructure.
5. **Production Firebase Credentials & Token Revocation:** Production Firebase project credentials must be wired and emulator flags kept disabled.
6. **Verified Backups & Scale Vector Store:** Automated `mongodump` backup/restore drills and evaluation of Atlas Vector Search / Qdrant once chunk volume exceeds `RAG_MAX_CANDIDATE_CHUNKS` (`5000` default) remain scheduled for Phase 5.
