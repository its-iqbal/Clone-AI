# System Architecture — IQBAL AI

**Document Version:** 1.2
**Status:** Updated for Phase 2 Implementation (Milestones 1.1–2.6 Complete)
**Architectural Style:** Modular Monolith with Replaceable Provider Adapters

---

## 1. Architectural Philosophy

We are building **IQBAL AI** as a **Modular Monolith**.

> **Why a Modular Monolith instead of Microservices?**  
> Microservices add network latency, distributed debugging headaches, and deployment complexity before you need them. A **Modular Monolith** runs as a single FastAPI application where each domain (Auth, Knowledge, Memory, Agents, Voice, Avatar) lives in its own isolated package with strict interfaces. If a single module later needs dedicated GPU hardware (like **LivePortrait** avatar rendering), we can extract *only that module* into a worker service without rewriting the rest of the system.

### Key Design Patterns
1. **Ports & Adapters (Hexagonal Boundaries):** Core business logic depends on Python `Protocol` interfaces (`LLMProvider`, `EmbeddingProvider`, `VectorStoreProvider`, `VoiceProvider`, `AvatarProvider`), never directly on vendor SDKs.
2. **Server-Side Pre-Retrieval Authorization:** Roles, `allowed_scopes`, and feature flags are resolved strictly on the server from the verified JWT + MongoDB `users` record, and enforced at the database/retriever layer *before* data enters an LLM prompt.
3. **Human-in-the-Loop (HITL) Safety:** Candidate memories require owner approval (and separate explicit confirmation to become `VERIFIED_FACT`), and agent approvals lock exact arguments via cryptographic hashing.

---

## 2. High-Level System Diagram

```mermaid
flowchart LR
    subgraph Client["Frontend (React + TypeScript + Vite + Tailwind)"]
        UI["Text Chat UI (Voice/Avatar in Phase 4)"]
        Admin["Owner Console (Docs, Memory, Approvals, Audit)"]
    end

    subgraph API["FastAPI Modular Monolith (Python 3.14.2)"]
        GW["API Router & Middleware (Auth, Rate Limit, Validation)"]
        Auth["auth & permissions"]
        Pers["personality"]
        Intell["intelligence (Orchestrator)"]
        Know["knowledge (RAG)"]
        Mem["memory (Hybrid)"]
        Agent["agents (Read/Draft + HITL)"]
        Voice["voice (Phase 4)"]
        Avatar["avatar (Mock -> Phase 4)"]
        Audit["audit & monitoring"]
    end

    subgraph Data["Data Layer"]
        Mongo[("MongoDB 8.2.3 Community (PyMongo AsyncMongoClient)")]
        Vec["VectorStoreProvider (Local Mongo+NumPy -> Qdrant/Atlas)"]
    end

    subgraph External["Replaceable External / Emulator Providers"]
        Gemini["Google Gemini API (google-genai)"]
        Firebase["Firebase Auth (Emulator Dev / Cloud Prod)"]
        EL["VoiceProvider (Deferred Phase 4)"]
        AV["AvatarProvider (Mock -> LivePortrait/Cloud Phase 4)"]
    end

    UI --> GW
    Admin --> GW
    GW --> Auth
    GW --> Intell
    GW --> Agent
    GW --> Voice
    GW --> Avatar
    Auth --> Firebase
    Auth --> Mongo
    Intell --> Pers
    Intell --> Know
    Intell --> Mem
    Intell --> Gemini
    Know --> Vec
    Know --> Mongo
    Mem --> Mongo
    Agent --> Intell
    Agent --> Mongo
    Voice --> EL
    Avatar --> AV
    GW --> Audit
    Audit --> Mongo
```

---

## 3. Logical Modules & Responsibilities

All backend modules live under `backend/app/modules/` and communicate through clean service interfaces:

| Module | Path | Responsibility |
| :--- | :--- | :--- |
| **`auth`** | `app/modules/auth/` | Verifies Firebase JWT tokens (via Emulator in dev, Firebase Auth in prod), maps UIDs to internal user records, and enforces one-time `OWNER` bootstrap rules. |
| **`permissions`** | `app/modules/permissions/` | Server-side RBAC (`OWNER`, `TRUSTED`, `GUEST`, `REVIEWER`), resolves `allowed_scopes` (`PUBLIC`, `TRUSTED`, `PRIVATE`, `CONFIDENTIAL`), enforces conversation ownership/sharing, and evaluates two-layer voice/avatar consent + permission gates. |
| **`personality`** | `app/modules/personality/` | Manages versioned personality traits, tone rules, and epistemic guardrails injected into prompts. |
| **`knowledge`** | `app/modules/knowledge/` | Document ingestion (preserving source/uploader provenance and defaulting to `UNVERIFIED`—never auto-promoting to `VERIFIED_FACT`), deterministic chunking, configurable embedding generation, scope-filtered RAG retrieval, and citation formatting. |
| **`memory`** | `app/modules/memory/` | Manages Working, Episodic, and Semantic memories, enforcing `approval_status` (`PENDING_APPROVAL` → `APPROVED`) and separate explicit epistemic confirmation (`VERIFIED_FACT` / `EXPLICIT_OPINION`). |
| **`intelligence`** | `app/modules/intelligence/` | Core orchestration pipeline: builds context, enforces prompt-injection boundaries, calls `LLMProvider`, parses structured epistemic responses. |
| **`agents`** | `app/modules/agents/` | Tool registry (initially `knowledge_search`, `summarize_document`, `create_draft` only), risk classification, and atomic, tamper-proof HITL approval queue (`APPROVED` → `EXECUTING`). |
| **`voice`** | `app/modules/voice/` | *(Phase 4)* STT/TTS behind `VoiceProvider`; checks both `owner_voice_clone_consent` and `user.can_access_cloned_voice`, plus audit logging. |
| **`avatar`** | `app/modules/avatar/` | Initially wired to `MockAvatarProvider` behind `AvatarProvider`; async job submission and status tracking; checks both `owner_avatar_consent` and `user.can_access_avatar`. |
| **`database`** | `app/core/database.py` | Manages `pymongo.AsyncMongoClient` connection pool, indexes, and health checks. |
| **`audit`** | `app/modules/audit/` | Append-only security event logging (`insert_one` only at app level + collection-scoped DB role denying `update`/`remove`), request correlation IDs, and owner-authorized audit log queries. |

---

## 4. Replaceable Provider Interfaces

External services are wrapped behind Python `Protocol` interfaces in `app/providers/`:

1. **`LLMProvider`** (`generate()`, `stream()`)
   - *Initial Adapter:* `GeminiLLMProvider` using the official **`google-genai`** SDK (`LLM_MODEL` configurable via env).
2. **`EmbeddingProvider`** (`embed_text()`, `embed_batch()`, `model_name`, `model_version`, `dimensions`)
   - *Initial Adapter:* `GeminiEmbeddingProvider` via `google-genai`. Model identifier, version, and vector dimensions are **configurable** (never hardcoded to an outdated model ID) and recorded on every stored chunk.
3. **`VectorStoreProvider`** (`upsert()`, `search(query_vector, allowed_scopes, top_k)`, `delete()`)
   - *Initial Local Adapter (Windows):* `MongoNumpyVectorStore` — MongoDB 8.2.3 Community Edition on Windows does **not** include Atlas `$vectorSearch` (which requires MongoDB Atlas or a separate Atlas Local `mongot` container). `MongoNumpyVectorStore` pre-filters chunks in MongoDB by `visibility_scope IN allowed_scopes` and computes cosine similarity in memory via `numpy`.
   - *Future Production/Scale Adapters:* **Qdrant** or **MongoDB Atlas Vector Search** (`$vectorSearch`).
4. **`VoiceProvider`** (`transcribe()`, `synthesize()`) — *Deferred to Phase 4 (text chat first)*.
   - *Candidate Adapter:* `ElevenLabsVoiceProvider` (`elevenlabs`).
5. **`AvatarProvider`** (`create_render_job()`, `get_job_status()`)
   - *Initial Adapter:* `MockAvatarProvider` (returns deterministic mock job status/response so contracts can be tested without GPU overhead).
   - *Phase 4 Evaluation:* **LivePortrait** (isolated Python 3.11/3.12 GPU worker over HTTP) vs. managed cloud avatar APIs.

---

## 5. End-to-End Request Flow (Chat + RAG + Epistemic Tagging)

1. **Authenticate & Authorize (Server-Side):** Client sends `Authorization: Bearer <Firebase_JWT>`. FastAPI dependency verifies the JWT (against Firebase Emulator in dev or Firebase Auth in prod) and loads `role`, `allowed_scopes`, and feature flags from MongoDB `users`. Any role/scope sent by the frontend is ignored.
2. **Input Sanitization & Untrusted Data Framing:** Pydantic v2 validates payload length/structure. User messages, uploaded documents, retrieved RAG text, and external content are treated as **untrusted input**; delimiters and schema validation alone do not prevent prompt injection, so tool allowlists and authorization are enforced deterministically in Python outside the LLM.
3. **Context Retrieval (Scope-Filtered):**
   - `knowledge` searches embeddings where `visibility_scope IN user.allowed_scopes`.
   - `memory` fetches relevant memories where `approval_status == "APPROVED"` and `visibility_scope IN user.allowed_scopes`.
   - `personality` loads the active personality profile for the user's server-resolved role.
4. **Orchestration (`intelligence`):** Combines system epistemic rules + personality + retrieved chunks + approved memories + conversation history, and calls `LLMProvider`.
5. **Response & Epistemic Verification:** Output includes answer text, cited `source_ids`, and `epistemic_tier` (`VERIFIED_FACT`, `EXPLICIT_OPINION`, or `AI_INFERENCE`).
6. **Persistence & Audit:** Store user/twin messages with `visibility_scope` inherited from (or stricter than) the parent conversation, optionally extract *candidate* memories with `approval_status = "PENDING_APPROVAL"` and `epistemic_tier = "AI_INFERENCE"`, and write an immutable `audit_logs` record.

---

## 6. Python 3.14.2 (Windows) Dependency Compatibility

All Phase 1–2 dependencies were verified directly against PyPI release metadata for **Python 3.14 (`cp314`) on Windows (`win_amd64`)** and pure-Python (`py3-none-any`) wheels:

| Package | Verified Version | Wheel Type (PyPI) | Notes |
| :--- | :--- | :--- | :--- |
| `fastapi` | `0.165.2` | `py3-none-any.whl` | Lists Python 3.14 classifier. |
| `uvicorn` | `0.55.0` | `py3-none-any.whl` | Lists Python 3.14 classifier; use pure-Python/default loop on Windows. |
| `pydantic` | `2.14.4` | `py3-none-any.whl` | Pydantic v2 required (v1 incompatible with 3.14). |
| `pydantic-core` | `2.50.5` | `cp314-win_amd64.whl` | Native binary wheel for Python 3.14 Windows. |
| `pydantic-settings` | `2.16.4` | `py3-none-any.whl` | Env configuration management. |
| `pymongo` | `4.20.2` | `cp314-win_amd64.whl` | Use `pymongo.AsyncMongoClient`; **do not use deprecated `motor`**. |
| `google-genai` | `3.9.0` | `py3-none-any.whl` | Official unified Gemini SDK (replaces deprecated `google-generativeai`). |
| `firebase-admin` | `7.8.0` | `py3-none-any.whl` | Transitive `cryptography` (`51.0.1` `abi3`/`cp314`) and `grpcio` (`1.86.0` `cp314-win_amd64.whl`) both have Windows 3.14 wheels. |
| `numpy` | `2.5.5` | `cp314-win_amd64.whl` | Used by `MongoNumpyVectorStore` for cosine similarity. |
| `pypdf` | `7.4.0` | `py3-none-any.whl` | In-memory PDF text extraction for Knowledge Base ingestion. |
| `python-multipart` | `0.0.34` | `py3-none-any.whl` | Bounded multipart document upload streaming in FastAPI. |
| `httpx` | `0.29.0` | `py3-none-any.whl` | FastAPI `TestClient` / async HTTP testing. |
| `pytest` / `pytest-asyncio` | `9.2.0` / `1.5.0` | `py3-none-any.whl` | Async unit & integration test runner. |
| `elevenlabs` *(Phase 4)* | `2.81.0` | `py3-none-any.whl` | Verified Python 3.14 classifier; deferred until Phase 4. |

**Unnecessary / Avoided Dependencies:** `motor` (deprecated), `google-generativeai` (deprecated), `faiss-cpu` (C++/SWIG Windows 3.14 wheel risk), and `torch` in the core web backend (isolated to Phase 4 worker if LivePortrait is chosen).

---

## 7. Proposed Repository Layout

```text
Iqbal-AI/
├── docs/                       # Architecture, DB, Security, Roadmap docs
├── backend/
│   ├── app/
│   │   ├── core/               # Config, database, logging, exceptions
│   │   ├── providers/          # Abstract interfaces + Gemini/Vector/MockAvatar adapters
│   │   ├── modules/            # auth, permissions, personality, knowledge, memory,
│   │   │                       # intelligence, agents, voice, avatar, audit
│   │   └── main.py             # FastAPI app entrypoint & router wiring
│   ├── tests/
│   ├── pyproject.toml
│   └── .env.example
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   ├── pages/
│   │   ├── services/           # Typed API client & Firebase Auth client
│   │   └── hooks/
│   ├── package.json
│   └── vite.config.ts
└── scripts/                    # DB index/role setup, backup/restore helpers
```

---

## 8. Phase 2 Implemented Architecture & Boundaries (Actual State)

- **Active Backend Routers (`/api/v1`):** `/health`, `/health/db`, `/auth/me`, `/users/*`, `/audit/logs`, `/chat`, `/conversations/*`, `/documents/*`, `/personality/*`. (`memory`, `voice`, `agents`, and `avatar` runtime endpoints are intentionally not mounted yet — planned for Phases 3–5.)
- **Implemented Providers (`backend/app/providers/`):** `GeminiLLMProvider` (default configurable `gemini-3.5-flash-lite`), `GeminiEmbeddingProvider` (default configurable `gemini-embedding-001`, 768 dims), and `MongoNumpyVectorStore`, cached per app settings on `app.state`.
- **Implemented Frontend Routes (`frontend/src/`):** `/login`, `/` (Overview), `/chat` (Gemini + Personality + grounded Citation cards), `/knowledge` (`OWNER` console), `/personality` (`OWNER` version console + `TRUSTED` read-only view), `/users` (`OWNER`), `/audit` (`OWNER` + sanitized `REVIEWER`), plus explicit planned placeholders for Memory, Voice & Avatar, Agents & Tasks, and Settings.
