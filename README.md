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

## Planned Setup (Upcoming Milestones)

> **Current Status:** Milestone 1.1 (Project Foundation and Git) complete. Application code and dependency installation begin in Milestone 1.2+.

1. **Configure Environment:** Copy `backend/.env.example` to `backend/.env` and populate local values (never commit `.env`).
2. **Backend Dependencies (Milestone 1.2):** Activate `.venv` and install backend dependencies from `backend/pyproject.toml`.
3. **Database Setup (Milestone 1.2):** Run `scripts/setup_mongo_indexes.py` to initialize MongoDB indexes and collection-scoped least-privilege roles.
4. **Frontend Setup (Milestone 1.3):** Scaffold and install Vite + React + TypeScript dependencies in `frontend/`.
5. **Owner Bootstrap (Milestone 1.4):** Provision the initial `OWNER` account via `scripts/bootstrap_owner.py` using the Firebase Auth Emulator (local) or Firebase Auth (production).
