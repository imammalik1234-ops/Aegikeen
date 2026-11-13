"""Safe application errors; HTTP adapters can map the documented error codes."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ValidationIssue:
    index: int | None
    path: str
    code: str
    message: str


class IngestionError(Exception):
    def __init__(self, code: str, issues: tuple[ValidationIssue, ...] = ()) -> None:
        super().__init__(code)
        self.code = code
        self.issues = issues
