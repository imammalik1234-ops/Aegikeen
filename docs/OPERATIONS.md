# Backend deployment, backup and recovery runbook

**Scope:** Local/demo Compose. Production HTTPS, secret distribution, scheduled
backup storage and operational approval remain deployment decisions.
Do not apply acceptance scripts or migrations to the development/production DB
unless you explicitly intend that schema upgrade. Tests always use disposable DBs.

## Configuration

Copy `.env.example` to root `.env` and edit it locally. Never commit actual
environment files, database dumps or secrets. The root dotenv path is independent
of the current working directory; OS environment variables take precedence.

| Variable | Requirement |
|---|---|
| DATABASE_URL | PostgreSQL+psycopg URL; Compose host is db, host-side tooling uses localhost; supply secret outside Git |
| POSTGRES_DB / POSTGRES_USER / POSTGRES_PASSWORD | Must agree with DATABASE_URL; replace example local values for deployment |
| OUTBOX_MAX_ATTEMPTS | Required positive integer; no application default; 5 is the explicit acceptance-test policy |
| OUTBOX_LEASE_SECONDS | Required worker positive integer; approved value 60 |
| OUTBOX_RETRY_BASE_SECONDS | Required; approved initial ceiling 1 |
| OUTBOX_RETRY_CAP_SECONDS | Required, at least base; approved cap 300 |
| OUTBOX_POLL_SECONDS | Required positive integer; Compose example 1 |
| INGESTION_MAX_EVENTS | Optional; default/ceiling 100 |
| INGESTION_MAX_BODY_BYTES | Optional; default/ceiling 1048576 |
| INGESTION_MAX_EVENT_BYTES / INGESTION_MAX_PAYLOAD_BYTES | Optional; default/ceiling 262144 each |

Retry uses equal jitter in [half ceiling, ceiling], where the ceiling grows
exponentially to the cap. API and worker use the explicitly configured attempts
policy; new jobs store it. Existing jobs retain their persisted policy.
Compose explicitly forwards the four optional ingestion-limit variables to the API;
root `.env` or shell overrides can lower the defaults. CI checks this in a real container.

## Clean local deployment

From a clean checkout with Docker/Compose and configured root `.env`:

```bash
docker compose config --quiet
docker compose up -d --wait db
docker compose build api
docker compose run --rm --no-deps api alembic upgrade head
docker compose up -d --wait nginx
docker compose exec -T nginx nginx -t
curl --fail http://localhost:8000/api/v1/health/live
curl --fail http://localhost:8000/api/v1/health/ready
```

Only Nginx publishes HTTP port 8000. Uvicorn port 8000 is internal. PostgreSQL and
the frontend publish development ports; use private networking in production.
Compose binds source directories for local development; use immutable reviewed
images for deployment. Migrations are explicit, not performed by API startup.

The `processing` profile deliberately excludes the worker from default startup.
Enable it only after Fuad's tenant-scoped/idempotent processor is integrated:

```bash
docker compose --profile processing up -d worker
docker compose exec -T worker python -m app.workers.runner health
docker compose exec -T worker python -m app.workers.runner status
docker compose stop -t 70 worker
```

Before integration, handler_ready is false and health exits 1, even when the loop,
database and claim path work. Known event jobs wait without consuming attempts.
Do not register a placeholder success handler to make health green.

## Failure diagnosis

- Live 200 / ready 503: API process runs but cannot connect to DB. Responses omit connection details.
- Pending counts / oldest-pending age grow: check handler_ready, database, worker loop and poll configuration.
- dead_letter: inspect fixed last_error_code, attempts/max_attempts and timestamps using operator DB access.
- Retryable failure: job returns pending with a future available_at. There is no automatic dead-letter redrive.
- Worker stopped/crashed: lease expiry makes accepted work recoverable. Fence checks reject stale completion.
- Shutdown grace must exceed the configured lease; Compose uses 70 seconds for a 60-second lease.
- Notes/payloads/source credentials must never be pasted into logs or tickets.

API request logs contain server request_id, status and duration. Worker logs contain
worker/job IDs and fixed outcomes. Nginx logs omit queries and headers; malformed
transport requests may close without a standard application problem response.

## Backup policy and manual procedure

The chosen development/demo environment uses PostgreSQL 17 custom-format dumps.
Take a dump before every schema upgrade and after meaningful demo-data changes.
A deployment owner must schedule backups, set retention, encrypt/restrict storage
and verify off-host copies before production. This repository does not install a
scheduler or claim managed backups/PITR.

From Bash/WSL, with a backup destination OUTSIDE the repository:

```bash
backup_dir=../sentinel-backups
mkdir -p "$backup_dir"
backup_file="sentinel-db-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc -d "$POSTGRES_DB" -f /tmp/sentinel-backup.dump'
docker compose cp db:/tmp/sentinel-backup.dump "$backup_dir/$backup_file"
```

Dumps may contain sensitive evidence and credential hashes; restrict file access
and never add them to Git. Verify a restore into a NEW database, never overwrite
the live DB during rehearsal:

```bash
docker compose exec -T db sh -c 'createdb -U "$POSTGRES_USER" sentinel_restore_review'
docker compose cp "$backup_dir/$backup_file" db:/tmp/sentinel-restore.dump
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" --exit-on-error --no-owner -d sentinel_restore_review /tmp/sentinel-restore.dump'
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d sentinel_restore_review -c "SELECT version_num FROM alembic_version"'
```

Verify application invariants and counts in the restored DB before planning
cutover. Match the app image to its schema revision; do not point a new app at an
older schema. The verified source-code ZIP is separate from a database backup.

## Rollback

Stop API/worker writers, retain logs and take a fresh DB backup. Prefer restoring
a verified backup into a fresh database and changing the secret DATABASE_URL to
that target, using the matching previous app image. Restart, check readiness,
and verify tenant-scoped reads before accepting traffic. Keep the original DB
for investigation. Migration downgrade deletes affected tables; use it only for
approved disposable tests or an explicitly reviewed data-loss plan.

## Acceptance and exact evidence

With PostgreSQL 17 and a test role allowed to CREATE DATABASE, from backend:

```bash
export OUTBOX_MAX_ATTEMPTS=5
ruff check app tests migrations
ruff format --check app tests migrations
python -m compileall -q app tests migrations
pytest -q
```

DATABASE_URL selects the test server/admin DB. Tests create, identity-check,
migrate and remove unique disposable databases; they never migrate that admin DB.
Repeat on Python 3.12 and 3.13. Unit-only runs use `pytest -m "not postgres"`.

CI starts real Nginx/Compose, explicitly migrates its disposable CI DB, checks
ingress limits/request IDs/query-safe logs, private Uvicorn, DB/worker connectivity
and worker shutdown. `deploy/verify_restore.py` separately creates fresh synthetic
source/target DBs, migrates/dumps/restores them and checks schema/data. It never
migrates the configured application DB. See [handover](BACKEND_HANDOVER.md) for
actual local/CI outcomes; static configuration checks are not runtime evidence.
