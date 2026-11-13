# Database migrations

Alembic owns schema evolution. The initial `0001_baseline` revision is intentionally
empty because no domain models exist yet. See `../README.md` for commands.

The application and Alembic read the repository-root `.env` as UTF-8, regardless of
the working directory; OS environment variables take precedence. `backend/.env`
is not loaded. Container URLs use `db`; host-side commands need `localhost`.
From the repository root, run `alembic -c backend/alembic.ini upgrade head`;
from any other directory, pass the absolute configuration path. Alembic 1.16+
resolves paths using `path_separator = os` to preserve Windows drive letters and spaces.

When introducing models, import their modules in `env.py` so they register with
`Base.metadata` before autogeneration. Name check constraints explicitly; the shared
naming convention adds the table prefix. Review every generated migration, including
its downgrade, before applying it. Do not use `Base.metadata.create_all()` as a
substitute for migrations.
