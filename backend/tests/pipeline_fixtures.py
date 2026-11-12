"""Synthetic security evidence for pipeline transport tests, not detection rules."""

from ingestion_helpers import event


def security_events() -> tuple[dict, ...]:
    return (
        event(
            "auth-failure-1",
            event_class="authentication",
            event_type="authentication.login.failed",
            payload={
                "user": "analyst@example.test",
                "src_ip": "203.0.113.41",
                "reason": "bad_password",
            },
        ),
        event(
            "auth-failure-2",
            event_class="authentication",
            event_type="authentication.login.failed",
            payload={
                "user": "analyst@example.test",
                "src_ip": "203.0.113.41",
                "reason": "bad_password",
            },
        ),
        event(
            "process-started",
            event_class="process",
            event_type="process.started",
            payload={
                "pid": 812,
                "image": "/usr/bin/python3",
                "command_line": "python3 /tmp/audit.py",
            },
        ),
        event(
            "network-denied",
            event_class="network",
            event_type="network.connection.denied",
            payload={"src_ip": "10.0.0.12", "dst_ip": "198.51.100.44", "dst_port": 4444},
        ),
    )
