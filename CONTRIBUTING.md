# Contributing to Sentinel

## 1. Before starting

1. Read `docs/ARCHITECTURE.md` and the relevant architecture decision records.
2. Pick an issue from the current sprint and confirm its acceptance criteria.
3. Coordinate API/schema changes with the owners of dependent modules.
4. Create a branch from the latest `main`.

## 2. Branch and commit conventions

Branch names:

- `feat/123-batch-ingestion`
- `fix/145-tenant-filter`
- `docs/167-event-contract`
- `test/181-detection-regressions`

Use clear commit messages, for example:

- `feat(ingestion): persist event batches atomically`
- `fix(tenancy): enforce organization scope in alert queries`
- `docs(api): define batch response contract`

## 3. Pull request rules

- Link the corresponding issue using `Closes #123` when applicable.
- Explain what changed and why.
- Include tests for new behavior and regression tests for bugs.
- State whether a migration or API contract changed.
- Include screenshots for meaningful UI changes.
- Include security and tenant-isolation considerations where applicable.
- Request review from at least one other team member.
- Do not merge while CI is failing or review comments remain unresolved.

## 4. Definition of done

A task is done only when:

- Acceptance criteria are met.
- Relevant tests pass locally and in CI.
- Linting and formatting pass.
- Authorization and organization scoping are tested where relevant.
- Errors are handled without leaking secrets or sensitive event payloads.
- Documentation and API contracts are updated.
- The change is reviewed and merged into `main`.

## 5. Backend conventions

- Keep routers thin; place business logic in domain services.
- Keep Pydantic schemas separate from SQLAlchemy models.
- Use one SQLAlchemy session per request or worker unit of work.
- Use Alembic for schema changes; never manually patch a shared database.
- Put `organization_id` on tenant-owned records and scope queries server-side.
- Treat event payloads as untrusted input.
- Make ingestion and worker processing idempotent.

## 6. Frontend conventions

- Use TypeScript strict mode.
- Keep server state in TanStack Query; keep transient UI state local or in Zustand when shared.
- Put shareable filters, sorting, and selections in URL query parameters.
- Escape/render untrusted event content as text; never inject raw HTML.
- Do not treat frontend visibility as an authorization control.

## 7. Team ownership

- **Abdulmalik:** Backend architecture, database, platform, tenancy, authentication foundations, deployment and CI.
- **Fuad:** Event schema, normalization, detection rules, attack simulations and detection evaluation.
- **Ibrahim:** React application, analyst workflows, API integration and evidence-grounded AI investigation.

Ownership does not remove the requirement for cross-review and shared integration responsibility.
