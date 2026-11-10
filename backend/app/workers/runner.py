"""Worker process scaffold; replace the idle loop with the outbox dispatcher in Sprint 2."""

import logging
import signal
import time

from app.core.logging import configure_logging

logger = logging.getLogger("sentinel.worker")
_running = True


def _stop(_signum: int, _frame: object) -> None:
    global _running
    _running = False


def main() -> None:
    configure_logging()
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    logger.info("Sentinel worker started; no jobs are registered in the initial scaffold")
    while _running:
        time.sleep(1)
    logger.info("Sentinel worker stopped cleanly")


if __name__ == "__main__":
    main()
