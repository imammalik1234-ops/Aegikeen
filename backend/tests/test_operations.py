"""Readiness and operator visibility without exposing credentials or event data."""

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.api.v1.routes import health
from app.core.logging import JsonFormatter
from app.main import create_app
from app.workers import runner


@pytest.mark.postgres
def test_readiness_and_queue_counts(domain_engine, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    sessions = sessionmaker(bind=domain_engine)
    monkeypatch.setattr(health, "SessionLocal", sessions)
    monkeypatch.setattr(runner, "SessionLocal", sessions)
    with TestClient(create_app()) as client:
        assert client.get("/api/v1/health/ready").json() == {"status": "ready", "database": True}
    status = runner.queue_status()
    assert status["database"] and status["handler_ready"] is False
    assert all(
        type(status[key]) is int for key in ("pending", "processing", "completed", "dead_letter")
    )
    assert status["oldest_pending_age_seconds"] is None or status["oldest_pending_age_seconds"] >= 0


def test_database_outage_readiness_is_redacted(monkeypatch, caplog):
    monkeypatch.setattr(
        health, "SessionLocal", Mock(side_effect=RuntimeError("PRIVATE_DATABASE_VALUE"))
    )
    with TestClient(create_app()) as client:
        live = client.get("/api/v1/health/live")
        ready = client.get("/api/v1/health/ready")
    assert live.status_code == 200 and ready.status_code == 503
    assert "PRIVATE_DATABASE_VALUE" not in ready.text + caplog.text


def test_request_log_is_correlated_and_does_not_log_query_or_body(caplog):
    with caplog.at_level(logging.INFO, logger="sentinel.http"), TestClient(create_app()) as client:
        response = client.get("/api/v1/health/live?token=PRIVATE_QUERY")
    records = [json.loads(r.message) for r in caplog.records if r.name == "sentinel.http"]
    assert records[-1]["request_id"] == response.headers["x-request-id"]
    assert "PRIVATE_QUERY" not in json.dumps(records)


def test_json_log_format_is_parseable():
    record = logging.LogRecord(
        "sentinel.worker", logging.INFO, "", 0, '{"outcome":"stopped"}', (), None
    )
    assert json.loads(JsonFormatter().format(record))["outcome"] == "stopped"


def test_status_command_redacts_outage(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["runner", "status"])
    monkeypatch.setattr(
        runner, "queue_status", Mock(side_effect=RuntimeError("PRIVATE_DATABASE_VALUE"))
    )
    with pytest.raises(SystemExit) as e:
        runner.main()
    assert e.value.code == 1
    output = capsys.readouterr().out
    assert "PRIVATE_DATABASE_VALUE" not in output
    assert json.loads(output)["code"] == "QUEUE_STATUS_UNAVAILABLE"


@pytest.mark.postgres
def test_real_worker_process_starts_and_shuts_down_cleanly(domain_engine, tmp_path):
    environment = {
        **os.environ,
        "DATABASE_URL": domain_engine.url.render_as_string(hide_password=False),
        "OUTBOX_MAX_ATTEMPTS": "5",
        "OUTBOX_LEASE_SECONDS": "60",
        "OUTBOX_RETRY_BASE_SECONDS": "1",
        "OUTBOX_RETRY_CAP_SECONDS": "300",
        "OUTBOX_POLL_SECONDS": "1",
        "TMPDIR": str(tmp_path),
        "TMP": str(tmp_path),
        "TEMP": str(tmp_path),
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "app.workers.runner"],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 10
        heartbeat = tmp_path / "sentinel-worker-heartbeat.json"
        while not heartbeat.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert heartbeat.exists()
        if os.name == "nt":
            # Windows terminate() is a forced OS stop; verify restart/heartbeat only.
            process.terminate()
            process.communicate(timeout=10)
        else:
            process.terminate()
            _, logs = process.communicate(timeout=10)
            assert process.returncode == 0 and not heartbeat.exists()
            assert any(json.loads(line).get("outcome") == "stopped" for line in logs.splitlines())
    finally:
        if process.poll() is None:
            process.terminate()
            process.communicate(timeout=10)
