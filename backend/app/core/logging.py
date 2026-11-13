import json
import logging
from datetime import UTC, datetime


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        try:
            fields = json.loads(record.getMessage())
        except (ValueError, TypeError):
            fields = {"message": record.getMessage()}
        if not isinstance(fields, dict):
            fields = {"message": fields}
        return json.dumps(
            {
                "at": datetime.now(UTC).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                **fields,
            }
        )


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
