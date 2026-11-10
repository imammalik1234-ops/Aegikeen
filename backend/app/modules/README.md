# Domain modules

Create one module per business capability. Each module owns its schemas, services, and domain-specific persistence code. Keep API routers thin and avoid cross-module imports of internal implementation details.

Planned modules: identity, organizations, sources, ingestion, events, detection, alerts, incidents, audit.
