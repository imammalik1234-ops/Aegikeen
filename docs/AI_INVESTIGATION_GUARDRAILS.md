# AI Investigation Guardrails

## MVP capability

AI summarizes a bounded incident evidence pack and suggests investigation pivots. It does not decide whether an incident is true, change status/severity/verdict, or execute response actions.

## Evidence pack

Include stable IDs and only the minimum necessary fields from: incident, alerts, detection rule/version, matched events, entity context, timestamps and known data gaps.

## Required output shape

- **Observed:** facts supported directly by supplied evidence; every factual statement cites one or more evidence IDs.
- **Hypotheses:** possible explanations labelled as hypotheses, with evidence that would confirm/refute them.
- **Unknowns:** missing or stale data; "insufficient evidence" is acceptable.
- **Next steps:** read-only investigation pivots tied to evidence.

## Server-side validation

- Validate the output against a strict schema.
- Confirm every cited ID exists in the supplied evidence pack and belongs to the same authorized tenant.
- Reject or flag unsupported factual claims and unknown citation IDs.
- Never interpolate raw model output as HTML; render as text/structured UI.
- Do not permit model-initiated URLs, shell commands, SQL, or external actions.
- Keep core triage and incident actions operational when the model provider is unavailable.

## Prompt-injection handling

Treat usernames, URLs, process names, command lines, user agents and all raw log content as attacker-controlled. Prefer parsed fields, bound lengths, preserve data as structured values, and test with an injection corpus. No tools/actions are available to the model in the MVP.
