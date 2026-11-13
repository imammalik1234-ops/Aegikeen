"""Worker timing and health configuration cannot silently fall back."""

import sys
from datetime import UTC, datetime, timedelta
from json import dumps
from os import getpid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.workers import runner
from app.workers.config import WorkerSettings

TIMING = {
    "outbox_lease_seconds": 60,
    "outbox_retry_base_seconds": 1,
    "outbox_retry_cap_seconds": 300,
    "outbox_poll_seconds": 1,
}


def test_worker_timing_must_be_explicit_and_valid(monkeypatch):
    for key in TIMING:
        monkeypatch.delenv(key.upper(), raising=False)
    with pytest.raises(ValidationError):
        WorkerSettings(_env_file=None)
    assert WorkerSettings(**TIMING, _env_file=None).outbox_lease_seconds == 60
    for key, value in (
        ("outbox_lease_seconds", 0),
        ("outbox_retry_base_seconds", -1),
        ("outbox_retry_cap_seconds", 0),
        ("outbox_poll_seconds", 61),
        ("outbox_poll_seconds", "1.5"),
        ("outbox_poll_seconds", True),
    ):
        with pytest.raises(ValidationError):
            WorkerSettings(**(TIMING | {key: value}), _env_file=None)
    with pytest.raises(ValidationError):
        WorkerSettings(**(TIMING | {"outbox_retry_base_seconds": 301}), _env_file=None)


def test_health_distinguishes_loop_database_and_queue(monkeypatch, tmp_path):
    heartbeat = tmp_path / "heartbeat.json"
    monkeypatch.setattr(runner, "HEARTBEAT", heartbeat)
    assert runner.health(10) == {"alive": False, "database": False, "claim_ready": False}
    heartbeat.write_text(
        dumps({"pid": getpid(), "at": (datetime.now(UTC) - timedelta(seconds=20)).isoformat()}),
        encoding="utf-8",
    )
    assert runner.health(10) == {"alive": True, "database": False, "claim_ready": False}
    heartbeat.write_text(
        dumps({"pid": getpid(), "at": datetime.now(UTC).isoformat()}), encoding="utf-8"
    )

    class BrokenSession:
        def __enter__(self):
            raise ConnectionError("hidden-database-url")

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(runner, "SessionLocal", BrokenSession)
    assert runner.health(10) == {"alive": True, "database": False, "claim_ready": False}


def test_health_command_allows_one_full_lease(monkeypatch, capsys):
    observed = []
    monkeypatch.setattr(
        runner,
        "WorkerSettings",
        lambda: SimpleNamespace(outbox_lease_seconds=60, outbox_poll_seconds=1),
    )
    monkeypatch.setattr(
        runner,
        "health",
        lambda max_age_seconds: (
            observed.append(max_age_seconds)
            or {"alive": True, "database": True, "claim_ready": True}
        ),
    )
    monkeypatch.setattr(sys, "argv", ["runner", "health"])
    monkeypatch.setattr(runner, "production_handlers", lambda: {"event_batch.process": None})
    with pytest.raises(SystemExit) as exit_info:
        runner.main()
    assert exit_info.value.code == 0
    assert observed == [70]
    assert '"claim_ready": true' in capsys.readouterr().out


def test_health_command_is_unready_without_detection_handler(monkeypatch, capsys):
    monkeypatch.setattr(
        runner,
        "WorkerSettings",
        lambda: SimpleNamespace(outbox_lease_seconds=60, outbox_poll_seconds=1),
    )
    monkeypatch.setattr(
        runner,
        "health",
        lambda max_age_seconds: {"alive": True, "database": True, "claim_ready": True},
    )
    monkeypatch.setattr(runner, "production_handlers", dict)
    monkeypatch.setattr(sys, "argv", ["runner", "health"])
    with pytest.raises(SystemExit) as exit_info:
        runner.main()
    assert exit_info.value.code == 1
    assert '"handler_ready": false' in capsys.readouterr().out
