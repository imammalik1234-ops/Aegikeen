# Database migrations

Alembic migration environment will be initialized when the first domain models are agreed in Sprint 1. All shared schema changes must be committed as migrations. Do not use `Base.metadata.create_all()` as a substitute for production migrations.
