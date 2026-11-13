from typing import Literal

BatchStatus = Literal["accepted", "duplicate", "processing", "processed", "failed"]
EventClass = Literal["authentication", "process", "network"]
OutboxStatus = Literal["pending", "processing", "completed", "dead_letter"]
