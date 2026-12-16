# Development Roadmap — IQBAL AI

**Document Version:** 1.2
**Status:** Phase 1 & Phase 2 Complete (Phases 3–5 Planned)
**Approach:** Iterative, Phase-Gated Engineering (Text Chat First; Verify Every Milestone)

---

## Overview

```mermaid
flowchart LR
    P1["Phase 1: Foundation, Auth, RBAC & First Chat (5 Milestones)"] --> P2["Phase 2: Personality & Knowledge RAG (Mongo+NumPy)"]
    P2 --> P3["Phase 3: Hybrid Long-Term Memory"]
    P3 --> P4["Phase 4: Voice (STT/TTS) & Avatar Evaluation"]
    P4 --> P5["Phase 5: Agents (Read/Draft + HITL) & Hardening"]
```

---

## Phase 1: Foundation, Auth, RBAC & Core Text Chat (5 Milestones)

### Milestone 1.1: Project Foundation and Git
- **Objectives:** Initialize version control, protect secrets/virtual environments, and establish the monorepo directory structure without installing packages yet.
- **Files & Modules to Create:**
  - `.gitignore` (ignoring `.venv/`, `.env`, `node_modules/`, `backups/`, `__pycache__/`, `dist/`)
  - `README.md`
  - Directory skeletons: `backend/app/core/`, `backend/app/modules/`, `backend/app/providers/`, `backend/tests/`, `frontend/`, `scripts/`
  - `backend/.env.example` and `backend/pyproject.toml`
- **Dependencies Required:** None (Git CLI only; `.venv` already exists).
- **Tests to Perform:**
  - Run `git status` and verify `.venv` and dummy `.env` files are ignored.
- **Expected Successful Output:** Clean `git status` showing only intended tracked files and `docs/`.
- **Completion Criteria:** Repository initialized, initial commit created, `.gitignore` verified against secret leakage.

---

### Milestone 1.2: FastAPI Backend and MongoDB Connection
- **Objectives:** Build the FastAPI application skeleton, centralized `pydantic-settings` config, `pymongo.AsyncMongoClient` connection lifecycle, `/api/v1/health` endpoint, and initial `audit_logs` writer.
- **Files & Modules to Create:**
  - `backend/app/main.py`
  - `backend/app/core/config.py`
  - `backend/app/core/database.py` (using `pymongo.AsyncMongoClient`)
  - `backend/app/modules/audit/service.py` and `models.py`
  - `scripts/setup_mongo_indexes.py` (indexes + collection-scoped least-privilege DB role setup avoiding DB-wide `readWrite` so `audit_logs` allows `insert`/`find` only)
  - `backend/tests/test_health.py`
- **Dependencies Required (Verified Python 3.14.2 Windows):**
  - `fastapi==0.165.2`, `uvicorn==0.55.0`, `pydantic==2.14.4`, `pydantic-settings==2.16.4`, `pymongo==4.20.2`, `pytest==9.2.0`, `pytest-asyncio==1.5.0`, `httpx==0.29.0`
- **Tests to Perform:**
  - `pytest backend/tests/test_health.py`
  - Start `uvicorn app.main:app` and `GET http://127.0.0.1:8000/api/v1/health`.
- **Expected Successful Output:** JSON `{ "status": "ok", "database": "connected" }` with HTTP `200`.
- **Completion Criteria:** Health endpoint passes automated tests and verifies live connection to local MongoDB 8.2.3.

---

### Milestone 1.3: React Frontend and API Integration
- **Objectives:** Scaffold the React + TypeScript + Vite + Tailwind CSS frontend, configure typed API client, and display live backend health status.
- **Files & Modules to Create:**
  - `frontend/package.json`, `frontend/tsconfig.json`, `frontend/vite.config.ts`, `frontend/tailwind.config.js`
  - `frontend/src/services/apiClient.ts`
  - `frontend/src/pages/HomePage.tsx`
  - `frontend/src/App.tsx`
- **Dependencies Required (Node.js 24.12.0 / npm 11.6.2):**
  - `react`, `react-dom`, `typescript`, `vite`, `@vitejs/plugin-react`, `tailwindcss`
- **Tests to Perform:**
  - `npm run build` (TypeScript type-check + production bundle)
  - Run Vite dev server and verify CORS-permitted health fetch from `127.0.0.1:8000`.
- **Expected Successful Output:** Frontend renders "IQBAL AI — Backend Connected" without CORS or TypeScript errors.
- **Completion Criteria:** Clean TypeScript build and verified frontend-to-backend HTTP round-trip.

---

### Milestone 1.4: Authentication and RBAC
- **Objectives:** Integrate **Firebase Authentication Emulator** (local) and **Firebase Authentication** (prod) with server-side JWT verification, `users` collection lookup, secure one-time `OWNER` bootstrap, and RBAC/scope enforcement (`OWNER`, `TRUSTED`, `GUEST`).
- **Files & Modules to Create:**
  - `backend/app/modules/auth/firebase.py` (checks `FIREBASE_AUTH_EMULATOR_HOST` in dev; blocks emulator flag in prod)
  - `backend/app/modules/auth/dependencies.py` (`get_current_user`)
  - `backend/app/modules/permissions/service.py` (server-side role & `allowed_scopes` resolution)
  - `backend/app/modules/auth/router.py` (`/api/v1/auth/me`)
  - `scripts/bootstrap_owner.py` (one-time `OWNER` provisioning when zero owners exist; locks permanently afterward)
  - `frontend/src/services/firebase.ts` (connects to Auth Emulator on localhost)
  - `frontend/src/components/LoginForm.tsx`
  - `backend/tests/test_auth_rbac.py`
- **Dependencies Required:**
  - Backend: `firebase-admin==7.8.0` (verified Python 3.14 Windows wheels for `cryptography` and `grpcio`)
  - Frontend: `firebase` JS SDK; Firebase CLI (`firebase-tools`) for local Auth Emulator
- **Tests to Perform:**
  - Unit tests with mocked/emulated tokens verifying: (a) missing/invalid token returns `401`, (b) client-supplied role headers are ignored, (c) `GUEST` resolves only `["PUBLIC"]`, `OWNER` resolves all four scopes, (d) public registration/API calls cannot create or promote an `OWNER`, and bootstrap fails once an `OWNER` exists.
- **Expected Successful Output:** Logged-in user sees their server-resolved role and allowed scopes on `/api/v1/auth/me`, and `AUTH_LOGIN` / `OWNER_BOOTSTRAP` appear in `audit_logs`.
- **Completion Criteria:** All auth, bootstrap, and RBAC tests pass; zero reliance on frontend-supplied roles/scopes.

---

### Milestone 1.5: Gemini Integration and First Working Text Chat
- **Objectives:** Implement `LLMProvider` + `GeminiLLMProvider` (`google-genai`), basic `conversations` and `messages` persistence (with visibility inheritance), and the first authenticated text chat loop.
- **Files & Modules to Create:**
  - `backend/app/providers/llm.py` (`LLMProvider` Protocol)
  - `backend/app/providers/gemini_llm.py` (`GeminiLLMProvider`)
  - `backend/app/modules/intelligence/service.py` & `router.py` (`POST /api/v1/chat`)
  - `backend/app/modules/avatar/mock_provider.py` (`MockAvatarProvider` stub behind `AvatarProvider` Protocol)
  - `frontend/src/pages/ChatPage.tsx`
  - `backend/tests/test_chat.py`
- **Dependencies Required:**
  - Backend: `google-genai==3.7.0`
- **Tests to Perform:**
  - Mocked `LLMProvider` unit tests for `POST /api/v1/chat` (including `CONFIDENTIAL` conversation isolation and proving a matching `visibility_scope` does not grant access to another user's conversation without explicit sharing).
  - Live manual smoke test with Gemini API key in `backend/.env`.
- **Expected Successful Output:** Authenticated user sends a text message in React UI, receives a persisted Gemini response tagged with `epistemic_tier`, and messages are stored in MongoDB with inherited `visibility_scope`.
- **Status:** **Completed** — Milestones 1.1–1.5 implemented and verified (FastAPI + PyMongo async foundation, React + Tailwind v4 dashboard, Firebase Auth Emulator + server-side RBAC + single-OWNER bootstrap + sanitized `REVIEWER` audit viewer, Gemini chat with concurrent turn guards and per-user rate limiting).

---

## Phase 2: Personality Engine & Personal Knowledge Base (RAG)
- **Status:** **Completed (Milestones 2.1–2.6)**
- **Implemented Deliverables:**
  - `personality` module (`Milestone 2.1`): immutable versioned profiles, default `"Iqbal Core Persona v1"`, role-aware communication tone/guidance, atomic compare-and-swap active pointer (`personality_state`), and confirmation-gated activation.
  - AI & Vector Providers (`Milestone 2.2`): `EmbeddingProvider` / `GeminiEmbeddingProvider` (`gemini-embedding-001` configurable), `VectorStoreProvider` / `MongoNumpyVectorStore` (`numpy`) with pre-filtering by `visibility_scope`, deterministic incremental scoring, and fail-closed less-restrictive metadata quarantine.
  - `knowledge` ingestion & document API (`Milestone 2.3`): streaming 5 MB limit, in-memory PDF (`pypdf`)/TXT/Markdown/JSON extraction and manual notes, deterministic chunking, `UNVERIFIED` (`AI_INFERENCE`) default, explicit `OWNER` verification/revocation, fail-closed cleanup/reindexing, and non-vector chunk inspection.
  - Personality + RAG Chat Integration (`Milestone 2.4`): scope-safe `RAGRetrievalService`, prompt-injection boundary tagging, grounded `CitationRecord` persistence, server-side `epistemic_tier` derivation, and live citation scope re-verification on history reads (`Milestone 2.6`).
  - Frontend Owner Console & Production Hardening (`Milestones 2.5–2.6`): Knowledge Base (`/knowledge`), My Personality (`/personality`, `OWNER` console + `TRUSTED` read-only view), Chat citation cards, security headers (`Cache-Control: no-store`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, prod HSTS), sanitized 422 responses, app-scoped provider caching, and frontend auth race guards.
- **Note:** Long-term memory (Phase 3), Voice/Avatar rendering (Phase 4), HITL Agents (Phase 5), and full distributed production infrastructure remain pending.

---

## Phase 3: Hybrid Long-Term Memory & Owner Approval Gate
- **Objectives:**
  - Implement `memory` module (Working, Episodic, and Semantic memories).
  - Extract candidate memories with `approval_status = "PENDING_APPROVAL"`, `epistemic_tier = "AI_INFERENCE"`, and full `source_provenance`.
  - Build Owner Memory Review UI with two distinct actions: **Approve** (`approval_status = "APPROVED"`, keeps `AI_INFERENCE`) and **Confirm Fact/Opinion** (explicitly promotes `epistemic_tier` to `VERIFIED_FACT` or `EXPLICIT_OPINION`).
- **Deliverables:** End-to-end memory extraction, approval, explicit epistemic confirmation, and recall workflow.

---

## Phase 4: Voice Services (STT/TTS) & Avatar Provider Evaluation
- **Objectives:**
  - Add STT and TTS behind `VoiceProvider` (candidate: `elevenlabs==2.81.0`).
  - Enforce two-layer likeness authorization (`owner_consent_policies` + `users.can_access_cloned_voice` / `can_access_avatar`) and audit logging.
  - Evaluate actual avatar backends (**LivePortrait** isolated Python 3.11/3.12 GPU worker vs. managed cloud avatar APIs) to replace `MockAvatarProvider` behind `AvatarProvider`.
- **Deliverables:** Authorized voice chat and async `media_jobs` avatar rendering with graceful text-mode fallback.

---

## Phase 5: Intelligent Agents (Read/Draft + HITL) & Hardening
- **Objectives:**
  - Implement `agents` module limited to `knowledge_search` (`READ_ONLY`), `summarize_document` (`READ_ONLY`), and `create_draft` (`LOW_IMPACT_WRITE`). No automatic email sending or irreversible external actions.
  - Implement tamper-resistant `agent_approvals` (`arguments_hash`, `expires_at`, `idempotency_key`, `OWNER`-only approval, and atomic `APPROVED` → `EXECUTING` state transition before execution).
  - Security hardening: prompt-injection test suite, rate limiting, CORS tightening, restrictive MongoDB `audit_logs` permissions, `mongodump` backup/restore verification, and optional migration path to **Qdrant** or **MongoDB Atlas Vector Search**.
- **Deliverables:** Audited read/draft agent workflows, verified backup/restore scripts, and production readiness checklist.
