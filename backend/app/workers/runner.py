"""Independent worker command and container readiness probe."""

import json
import logging
import os
import signal
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.logging import configure_logging
from app.db.session import SessionLocal
from app.modules.ingestion.models import OutboxJob
from app.workers.config import WorkerSettings
from app.workers.handlers import EVENT_BATCH_PROCESS, production_handlers
from app.workers.outbox import OutboxWorker

logger = logging.getLogger("sentinel.worker")
HEARTBEAT = Path(tempfile.gettempdir()) / "sentinel-worker-heartbeat.json"


def _heartbeat(worker_id: str) -> None:
    data = {"worker_id": worker_id, "pid": os.getpid(), "at": datetime.now(UTC).isoformat()}
    temporary = HEARTBEAT.with_name(f"{HEARTBEAT.name}.{os.getpid()}")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.replace(HEARTBEAT)


def health(max_age_seconds: int) -> dict[str, bool]:
    """Distinguish a live loop from DB connectivity and queue-lock readiness."""

    state = {"alive": False, "database": False, "claim_ready": False}
    try:
        snapshot = json.loads(HEARTBEAT.read_text(encoding="utf-8"))
        os.kill(snapshot["pid"], 0)
        state["alive"] = True
        age = (datetime.now(UTC) - datetime.fromisoformat(snapshot["at"])).total_seconds()
        if age < 0 or age > max_age_seconds:
            return state
    except (OSError, ValueError, KeyError, TypeError):
        return state
    try:
        with SessionLocal() as session, session.begin():
            session.execute(text("SELECT 1")).scalar_one()
            state["database"] = True
            # A read-only SKIP LOCKED probe checks queue access without claiming work.
            session.execute(
                select(OutboxJob.id)
                .where(
                    or_(
                        (OutboxJob.status == "pending")
                        & (OutboxJob.available_at <= text("clock_timestamp()")),
                        (OutboxJob.status == "processing")
                        & (OutboxJob.lease_expires_at <= text("clock_timestamp()")),
                    )
                )
                .with_for_update(skip_locked=True)
                .limit(1)
            ).first()
            state["claim_ready"] = True
    except Exception:
        # Probe failures must not expose SQL or connection details.
        return state
    return state


def queue_status() -> dict:
    """Operator-only aggregate visibility; no tenant/event/credential data."""
    with SessionLocal() as session, session.begin():
        counts = dict(
            session.execute(select(OutboxJob.status, func.count()).group_by(OutboxJob.status)).all()
        )
        lag = session.scalar(
            select(
                func.extract("epoch", func.clock_timestamp() - func.min(OutboxJob.created_at))
            ).where(OutboxJob.status == "pending")
        )
    return {
        "database": True,
        "handler_ready": EVENT_BATCH_PROCESS in production_handlers(),
        "pending": counts.get("pending", 0),
        "processing": counts.get("processing", 0),
        "completed": counts.get("completed", 0),
        "dead_letter": counts.get("dead_letter", 0),
        "oldest_pending_age_seconds": max(0, float(lag)) if lag is not None else None,
    }


def serve(worker: OutboxWorker, stop: Event, poll_seconds: int) -> None:
    """Finish an in-flight job on signal; retry database polling after outages."""

    while not stop.is_set():
        _heartbeat(worker.worker_id)
        try:
            result = worker.run_once()
        except SQLAlchemyError:
            # The lease or pending row remains durable after a DB failure.
            logger.error(
                "%s", json.dumps({"worker_id": worker.worker_id, "outcome": "database_unavailable"})
            )
            result = None
        except Exception:
            # Unexpected cycle failures are also redacted and retried.
            logger.error(
                "%s", json.dumps({"worker_id": worker.worker_id, "outcome": "worker_cycle_error"})
            )
            result = None
        _heartbeat(worker.worker_id)
        if result is None:
            stop.wait(poll_seconds)


def main() -> None:
    configure_logging()
    if len(sys.argv) > 1 and sys.argv[1] == "status":
        try:
            print(json.dumps(queue_status()))
        except Exception:
            print(json.dumps({"database": False, "code": "QUEUE_STATUS_UNAVAILABLE"}))
            raise SystemExit(1) from None
        return
    config = WorkerSettings()
    if len(sys.argv) > 1 and sys.argv[1] == "health":
        # A valid in-flight handler may occupy the process for one full lease.
        state = health(
            max_age_seconds=max(config.outbox_lease_seconds + 10, config.outbox_poll_seconds * 3)
        )
        state["handler_ready"] = EVENT_BATCH_PROCESS in production_handlers()
        print(json.dumps(state))
        raise SystemExit(0 if all(state.values()) else 1)

    stop = Event()

    def request_stop(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    worker = OutboxWorker(
        SessionLocal,
        production_handlers(),
        lease_seconds=config.outbox_lease_seconds,
        retry_base_seconds=config.outbox_retry_base_seconds,
        retry_cap_seconds=config.outbox_retry_cap_seconds,
    )
    logger.info("%s", json.dumps({"worker_id": worker.worker_id, "outcome": "started"}))
    try:
        serve(worker, stop, config.outbox_poll_seconds)
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        logger.info("%s", json.dumps({"worker_id": worker.worker_id, "outcome": "stopped"}))


if __name__ == "__main__":
    main()
