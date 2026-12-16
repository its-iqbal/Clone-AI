# IQBAL AI — Personal Digital Twin

**IQBAL AI** is a production-oriented **Personal AI Digital Twin** designed to represent its owner authentically across text, voice, and visual avatar interfaces. It is grounded in verified personal knowledge, hybrid long-term memory, explicit epistemic honesty, and strict server-side role-based access control (RBAC).

---

## Architecture Overview

IQBAL AI follows a **Modular Monolith** architecture with **Ports & Adapters** for external AI, vector, voice, and avatar providers:

- **Frontend:** React + TypeScript + Vite + Tailwind CSS (`frontend/`)
- **Backend:** Python 3.14.2 + FastAPI (`backend/app/`)
- **Database:** MongoDB 8.2.3 via `pymongo.AsyncMongoClient`
- **AI & Intelligence:** Google Gemini API (`google-genai`) behind `LLMProvider` and `EmbeddingProvider` interfaces
- **Authentication & RBAC:** Firebase Authentication (Firebase Auth Emulator for local dev) + server-side `OWNER` / `TRUSTED` / `GUEST` / `REVIEWER` role and visibility-scope enforcement
- **Security & Auditability:** Pre-retrieval scope filtering, conversation ownership/sharing checks, tamper-resistant agent approvals, and database-enforced append-only `audit_logs`

For full technical specifications, see the `docs/` directory:
- [Project Requirements](docs/PROJECT_REQUIREMENTS.md)
- [System Architecture](docs/SYSTEM_ARCHITECTURE.md)
- [Database Design](docs/DATABASE_DESIGN.md)
- [Security Policy](docs/SECURITY_POLICY.md)
- [Development Roadmap](docs/DEVELOPMENT_ROADMAP.md)

---

## Prerequisites

- **Python:** 3.14.2 (with existing virtual environment in `.venv/`)
- **Node.js & npm:** Node.js 24.x and npm 11.x
- **Database:** MongoDB 8.2.3 Community Edition (running locally)
- **Version Control:** Git

---

## Repository Structure

```text
Iqbal-AI/
├── docs/                       # Architecture, database, security, and roadmap specs
├── backend/
│   ├── app/
│   │   ├── core/               # Config, database, logging, exceptions
│   │   ├── providers/          # Replaceable AI, vector, voice, and avatar adapters
│   │   └── modules/            # Domain modules (auth, permissions, personality,
│   │                           # knowledge, memory, intelligence, agents, voice, avatar, audit)
│   ├── tests/                  # Automated unit and integration tests
│   ├── pyproject.toml          # Backend metadata and dependency definitions
│   └── .env.example            # Environment variable template (no secrets)
├── frontend/
│   └── src/                    # React + TypeScript application
│       ├── components/
│       ├── pages/
│       ├── services/
│       └── hooks/
└── scripts/                    # Bootstrap, index setup, and backup/restore utilities
```

---

## Local Development Setup & Usage

> **Current Status:** **Phase 2 Complete (Milestones 1.1–2.6).** Text Chat, Firebase Auth + Server-Side RBAC, Versioned Personality Engine, Document Ingestion & Scope-Filtered RAG (`MongoNumpyVectorStore`), and the Frontend Owner Console are implemented and tested locally. Phases 3–5 (Long-Term Memory, Voice/Avatar, HITL Agents, and full production infrastructure hardening) remain upcoming.
>
> **Important:** Passing local automated and emulator tests does **not** constitute production deployment readiness; see [Security Policy — Production Deployment Blockers](docs/SECURITY_POLICY.md#8-phase-2-implemented-controls-known-limitations--production-deployment-blockers).

1. **Configure Backend Environment:** Copy `backend/.env.example` to `backend/.env`, set a real `GEMINI_API_KEY`, and configure `MONGODB_URI`, `FIREBASE_PROJECT_ID`, and local `FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099` (never commit `.env`).
2. **Backend Dependencies:** Use the root virtual environment (`.venv`, Python 3.14.2) with dependencies from `backend/pyproject.toml`.
3. **Database Indexes:** Run `.\.venv\Scripts\python.exe scripts\setup_mongo_indexes.py` to initialize MongoDB indexes on `iqbal_ai`.
4. **Owner Bootstrap:** Provision the first `OWNER` account via `.\.venv\Scripts\python.exe scripts\bootstrap_owner.py` against the Firebase Auth Emulator (local) or Firebase Auth (production).
5. **Run Local Stack:**
   - **Firebase Auth Emulator:** `firebase emulators:start --only auth --project iqbal-ai-local`
   - **FastAPI Backend:** `uvicorn app.main:app --host 127.0.0.1 --port 8000` (inside `backend/`)
   - **Frontend Dashboard:** `npm run dev -- --host 127.0.0.1 --port 5173` (inside `frontend/`, with `VITE_USE_FIREBASE_EMULATOR=true` in local dev)

### Implemented API Surface (Phase 1–2)
- `GET /api/v1/health`, `GET /api/v1/health/db` — application liveness and MongoDB connectivity
- `GET /api/v1/auth/me`, `/api/v1/users/*` — Firebase-verified identity and OWNER-only user management
- `GET /api/v1/audit/logs` — append-only audit inspection (`OWNER` full, `REVIEWER` sanitized)
- `POST /api/v1/chat`, `GET /api/v1/conversations`, `GET /api/v1/conversations/{id}/messages` — personality- & RAG-grounded chat with live citation scope verification
- `GET /api/v1/personality/active`, `GET|POST /api/v1/personality/versions`, `POST /api/v1/personality/versions/{version}/activate` — versioned persona management
- `POST /api/v1/documents/upload`, `POST /api/v1/documents/notes`, `GET|PATCH|DELETE /api/v1/documents/*`, `POST /confirm`, `POST /reindex`, `GET /chunks` — OWNER-only document lifecycle and explicit verification
