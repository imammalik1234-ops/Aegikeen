import json
from copy import deepcopy


def event(external_id: str = "event-1", **changes) -> dict:
    return {
        "schema_version": "1.0",
        "external_event_id": external_id,
        "event_class": "process",
        "event_type": "process.started",
        "occurred_at": "2026-11-12T08:30:00Z",
        "payload": {"pid": 42, "vendor": {"name": "synthetic"}},
        **deepcopy(changes),
    }


def body(*events: dict) -> bytes:
    return json.dumps({"events": list(events)}, ensure_ascii=False).encode("utf-8")
