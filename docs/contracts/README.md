# Sentinel machine-readable contracts

- [Event v1 JSON Schema](event-v1.schema.json)
- [Batch request v1 JSON Schema](event-batch-request-v1.schema.json)
- [Batch response v1 JSON Schema](event-batch-response-v1.schema.json)
- [Problem/error v1 JSON Schema](problem-v1.schema.json)
- [Human-readable API/event contract](../API_CONTRACTS.md)
- [Synthetic examples](examples/)

Schemas use JSON Schema Draft 2020-12. Runtime validation must assert UUID/date-time formats, require explicit timezone offsets, enforce serialized byte limits, and check external event ID uniqueness across an array. JSON Schema alone does not enforce those database and transaction invariants.

The top-level event envelope is strict. The payload object is intentionally extensible; normalization owns mapping known fields and must preserve the submitted raw payload.
