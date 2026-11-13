"""CI smoke test for the public Nginx boundary; requires running Compose services."""

import http.client
import json
import re
import socket
import subprocess
import time
from uuid import UUID

HOST = "127.0.0.1"
PORT = 8000
FAKE_TOKEN = "snt_v1_" + "A" * 43


def request(raw: bytes) -> tuple[int, dict[str, str], bytes]:
    with socket.create_connection((HOST, PORT), timeout=5) as connection:
        connection.settimeout(40)
        connection.sendall(raw)
        response = http.client.HTTPResponse(connection)
        response.begin()
        return (
            response.status,
            {name.lower(): value for name, value in response.getheaders()},
            response.read(),
        )


def main() -> None:
    compose = ["docker", "compose", "--env-file", ".env.example"]
    api_id = subprocess.run(
        [*compose, "ps", "-q", "api"], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert api_id
    bindings = json.loads(
        subprocess.run(
            [
                "docker",
                "inspect",
                "--format",
                "{{json .HostConfig.PortBindings}}",
                api_id,
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    assert not bindings, "Uvicorn must not be host-published"
    status, headers, body = request(
        (
            f"GET /api/v1/health/live?token={FAKE_TOKEN} HTTP/1.1\r\n"
            "Host: localhost\r\nX-Request-ID: untrusted-client-id\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
    )
    assert status == 200
    assert UUID(headers["x-request-id"]).version == 4
    assert headers["x-request-id"] != "untrusted-client-id"
    assert FAKE_TOKEN.encode() not in body

    status, _, _ = request(
        b"GET /api/v1/health/ready HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
    )
    assert status == 200

    status, headers, body = request(
        b"POST /api/v1/events/batch HTTP/1.1\r\n"
        b"Host: localhost\r\nContent-Length: 1048577\r\n"
        b"Expect: 100-continue\r\nConnection: close\r\n\r\n"
    )
    problem = json.loads(body)
    assert status == problem["status"] == 413
    assert problem["code"] == "REQUEST_TOO_LARGE"
    assert re.fullmatch(r"[0-9a-f]{32}", problem["request_id"])
    assert headers["x-request-id"] == problem["request_id"]

    malformed = (
        f"POST /api/v1/events/batch?token={FAKE_TOKEN} HTTP/1.1\r\n"
        "Host: localhost\r\nContent-Length: -1\r\nConnection: close\r\n\r\n"
    ).encode("ascii")
    try:
        status, _, _ = request(malformed)
        assert status == 400
    except (http.client.RemoteDisconnected, http.client.BadStatusLine):
        # Parser-level transport rejection can close the connection directly.
        pass

    with socket.create_connection((HOST, PORT), timeout=5) as connection:
        connection.settimeout(40)
        connection.sendall(
            b"POST /api/v1/events/batch HTTP/1.1\r\nHost: localhost\r\n"
            b"Content-Length: 100\r\nConnection: close\r\n\r\n{"
        )
        started = time.monotonic()
        try:
            response = http.client.HTTPResponse(connection)
            response.begin()
            assert response.status == 408
        except http.client.RemoteDisconnected:
            # Nginx may close a timed-out upload without a response body.
            pass
        assert 29 <= time.monotonic() - started < 40

    logs = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            ".env.example",
            "logs",
            "--no-color",
            "nginx",
            "api",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert FAKE_TOKEN not in logs
    assert "/api/v1/health/live" in logs
    subprocess.run(
        [*compose, "--profile", "processing", "up", "-d", "worker"],
        check=True,
        capture_output=True,
    )
    deadline = time.monotonic() + 20
    while True:
        probe = subprocess.run(
            [
                *compose,
                "exec",
                "-T",
                "worker",
                "python",
                "-m",
                "app.workers.runner",
                "health",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        state = json.loads(probe.stdout)
        if state["alive"] and state["database"] and state["claim_ready"]:
            break
        assert time.monotonic() < deadline
        time.sleep(1)
    assert state["handler_ready"] is False and probe.returncode == 1
    subprocess.run(
        [*compose, "stop", "-t", "70", "worker"], check=True, capture_output=True
    )
    worker_logs = subprocess.run(
        [*compose, "logs", "--no-color", "worker"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert '"outcome": "stopped"' in worker_logs
    print(
        "Nginx ingress, ready DB, private Uvicorn, safe logs, worker health and graceful shutdown verified"
    )


if __name__ == "__main__":
    main()
