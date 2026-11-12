# Sentinel

**A security monitoring and incident investigation platform.**

Sentinel is a three-person, 30-day MVP project focused on a reliable security-event pipeline, explainable rule-based detections, analyst workflows, and evidence-grounded AI assistance.

## Project status

- **Delivery window:** 10 November–9 December 2026
- **Team:** Abdulmalik (Backend & Platform), Fuad (Security Detection & Event Intelligence), Ibrahim (Frontend & AI Investigation)
- **Architecture:** Modular monolith with independently run API and worker processes
- **Initial stack:** FastAPI, PostgreSQL, SQLAlchemy 2, Alembic, React, TypeScript, Docker Compose, Pytest, GitHub Actions

See [`docs/SPRINT_PLAN.md`](docs/SPRINT_PLAN.md) for the delivery plan, [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the system design, and [`docs/GITHUB_SETUP.md`](docs/GITHUB_SETUP.md) for remote repository and board setup.

## MVP demonstration

The target demonstration is one complete, traceable workflow:

1. Register two organizations and show that their data is isolated.
2. Register an authenticated security source.
3. Submit a batch of security events.
4. Validate, persist, normalize, and process the events asynchronously.
5. Trigger a deterministic detection rule and create an alert with evidence references.
6. Group related alerts into an incident and investigate it in the dashboard.
7. Generate an AI-assisted explanation grounded in a bounded evidence pack; the analyst retains decision authority.

## Repository layout

```text
backend/       FastAPI application, database, migrations, worker, tests
frontend/      React + TypeScript analyst application
docs/          Architecture, decisions, sprint plan, API/event contracts
infra/         Local container and deployment configuration
.github/       CI, issue templates, pull request template
```

## Quick start

### Prerequisites

- Docker Desktop or Docker Engine with the Compose plugin
- Git
- Node.js 24 (or 22+) and npm (for local frontend development)
- Python 3.12+ (for local backend development; Docker is the easiest start)

### Start the stack

```bash
cp .env.example .env
docker compose up --build
```

- API health: <http://localhost:8000/api/v1/health/live>
- API documentation: <http://localhost:8000/docs>
- Frontend: <http://localhost:5173>

The backend implements PostgreSQL persistence/migrations, source credential lifecycle,
strict atomic HTTP ingestion, idempotency, Nginx ingress limits and the leased outbox
worker. Incident persistence, lifecycle services, HTTP adapters and activity history
are implemented behind explicit authorization and alert integration boundaries.
See [backend handover](docs/BACKEND_HANDOVER.md) for exact verification results.

Production detection/normalization and alert generation await Fuad. Human OIDC and
approved authorization policy are not connected; incident HTTP access denies by
default. Frontend screens and AI investigation await Ibrahim. RLS is not enabled.

Before Compose startup, set a positive `OUTBOX_MAX_ATTEMPTS` in the root `.env`
(the example deliberately leaves it blank). API readiness is `/api/v1/health/ready`.
Only Nginx publishes the HTTP API on port 8000; Uvicorn is internal. Compose does
not automatically apply migrations. Follow the [operations runbook](docs/OPERATIONS.md)
for migration, backup, restore, rollback and worker commands.

### Run backend tests locally

```bash
cd backend
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
ruff check app tests
ruff format --check app tests
pytest
```

### Run frontend locally

```bash
cd frontend
npm install
npm run dev
```

## Team workflow

- `main` is the integration branch and must remain runnable.
- Work on short-lived branches: `feat/<issue>-short-name`, `fix/<issue>-short-name`, or `docs/<issue>-short-name`.
- Open a pull request for every change; no direct pushes to `main`.
- At least one other team member reviews each PR.
- CI must pass before merge.
- Link every PR to an issue and update the sprint board when work starts or finishes.
- Keep PRs focused and small enough to review in one sitting.

Read [`CONTRIBUTING.md`](CONTRIBUTING.md) before making the first change.

## Security

Never commit `.env`, real credentials, customer data, private keys, access tokens, or unredacted production logs. See [`SECURITY.md`](SECURITY.md).


## Technical contracts

The implementation baselines for data ownership and API/event behavior are documented here:

- [Data Model v1](docs/DATA_MODEL.md) — tenant boundaries, relational entities, constraints, indexes and migration order.
- [API and Event Contracts v1](docs/API_CONTRACTS.md) — source authentication, event envelope, batch semantics, idempotency, errors and worker handoff.
- [Architecture decisions](docs/decisions/) — the rationale behind tenant isolation, atomic batches, the transactional outbox, domain separation and status storage.
- [Synthetic event examples](docs/contracts/examples/) — representative authentication, process and network events.

These documents distinguish implemented persistence/ingestion/worker infrastructure from pending detection, human authorization and analyst application integration. Incident routes are documented in [Incident API v1](docs/INCIDENT_API.md).
