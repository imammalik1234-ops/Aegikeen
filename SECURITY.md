# Security Policy

Sentinel is a security-monitoring project and must treat its own application, event pipeline, and analyst interface as security-sensitive.

## Reporting a vulnerability

Do not open a public issue containing exploit details, credentials, personal data, or customer logs. Contact the repository maintainers privately through GitHub's security advisory/reporting mechanism once it is enabled.

## Development security rules

- Never commit real secrets, tokens, private keys, customer data, or `.env` files.
- Keep `.env.example` limited to placeholders and development-only values.
- Store only source credential hashes; show a newly generated secret once.
- Do not log authentication secrets or full sensitive event payloads.
- Enforce organization access in backend services and database policies; UI checks are not sufficient.
- Treat log fields and event payloads as attacker-controlled input.
- Escape event content in the UI and do not render untrusted HTML.
- AI investigation must use a bounded evidence pack, cite stable evidence IDs, state unknowns, and never change an incident verdict or take external action.
- Use synthetic data for demos and tests.

## Demo environment

The Compose credentials are for local development only. They must not be reused in staging or production. Production deployment requires managed secrets, HTTPS, private database networking, backups, and a reviewed access policy.
