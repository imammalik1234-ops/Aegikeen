# Sentinel AI Architecture Decision

**Status:** Proposed for team approval  
**Research date:** 11 November 2026  
**Decision owner:** Ibrahim (AI investigation lead), with Abdulmalik (backend/platform) and Fuad (event intelligence)  
**Delivery target:** 30-day MVP

## 1. Executive decision

Sentinel will implement a **hybrid AI Security Investigation Engine**:

- Deterministic, versioned detection rules identify suspicious activity and create alerts.
- A deterministic correlation workflow groups related alerts into incidents.
- An AI investigation service analyses a bounded, tenant-authorized evidence pack and produces an evidence-linked explanation, hypotheses, unknowns, a timeline narrative and suggested next investigative steps.
- An analyst reviews the result and retains control of all decisions.

We are **not training a foundation model from scratch**. We are building Sentinel's domain-specific AI application layer: evidence selection, context construction, prompts, structured output contracts, citation verification, safety controls, evaluation and analyst experience.

The LLM is a reasoning component, not the source of truth, detection authority, database administrator or response agent.

## 2. Product responsibilities

### 2.1 What Sentinel's deterministic detection system owns

The detection engine remains responsible for:

- Evaluating normalized events against explicit detection rules.
- Producing reproducible rule matches.
- Assigning rule-defined alert severity.
- Recording the rule ID and rule version.
- Linking alerts to the exact events that supported the match.
- Applying deterministic, documented alert-correlation rules.

A fixed input and fixed rule version should produce reproducible results. The LLM must not silently change a rule verdict or severity.

### 2.2 What the AI investigation engine owns

The AI service may:

1. Explain why an alert or incident deserves attention, grounded in the existing detection and evidence.
2. Summarize related alerts and events.
3. Construct a chronological narrative from source timestamps.
4. Identify patterns, relationships and competing hypotheses.
5. State what the evidence does not establish.
6. Recommend additional investigative steps for the analyst.
7. Answer questions about the currently authorized incident evidence.

AI findings are advisory. A hypothesis is not a confirmed fact. A recommendation is not an executed response.

### 2.3 MVP scope and deferred scope

| Capability | MVP decision |
|---|---|
| Incident briefing and summary | Must deliver |
| Evidence-linked observations | Must deliver |
| Hypotheses and alternative explanations | Must deliver, clearly labelled |
| Timeline reconstruction | Must deliver |
| Suggested next investigation steps | Must deliver |
| Questions against one incident's evidence | Include if core flow remains on schedule |
| Cross-incident similarity search | Later |
| AI-generated or adaptive detection rules | Later, human-reviewed only |
| Autonomous response actions | Out of scope |
| Fine-tuning or custom foundation model | Out of scope |
| General-purpose vector RAG across all customer telemetry | Out of scope |

## 3. Model strategy

### 3.1 Recommended starting provider and model

Use a **provider adapter** so the domain layer does not depend on a single vendor SDK. For the first implementation, use the OpenAI Responses API through one adapter, subject to API account setup, budget approval and data-handling review.

Candidate models in the current official OpenAI API catalogue:

| Candidate | Listed standard input price / 1M tokens | Listed standard output price / 1M tokens | Intended role in our evaluation |
|---|---:|---:|---|
| GPT-6.1 Sol | $2 | $10 | Primary quality baseline for incident investigation |
| GPT-6 Luna | $0.10 | $0.50 | Lower-cost candidate; benchmark against Sol |
| GPT-6 Astra | $10 | $50 | Defer unless evaluation proves the extra cost is justified |

The published catalogue describes Sol as near-Astra performance at lower cost and Luna as the efficient model for focused, high-volume work. Those descriptions are vendor guidance, not proof that either model will perform well on Sentinel's data. We must test both on the same labelled incidents before making a final production model choice.

Illustrative cost calculation, excluding retries and any non-token charges:
- 8,000 input tokens + 1,000 output tokens on GPT-6.1 Sol: approximately $0.026.
- The same token volume on GPT-6 Luna: approximately $0.0013.

These illustrative calculations use the catalogue's listed standard per-token rates for the assumed request size. Actual billing can vary with context-length tier, cached tokens, processing mode, regional processing, retries and other applicable charges; verify current pricing before setting a budget.

**Decision:** Start implementation against GPT-6.1 Sol as the quality baseline. Run a small comparative evaluation against GPT-6 Luna. Set the model ID through configuration (**SENTINEL_AI_MODEL**); do not scatter vendor model names across application code. Do not use Astra by default.

### 3.2 Why not self-host or fine-tune immediately?

A self-hosted open-weight model may become appropriate when customer deployment, data-residency, offline operation or predictable high-volume economics require it. It also creates responsibilities for GPU capacity, inference serving, model updates, monitoring, quantization and security.

Fine-tuning is premature until Sentinel has a reviewed, permissioned, representative labelled dataset and a measured failure mode that prompting, retrieval and structured outputs cannot solve.

For this month, focus on building a reliable investigation workflow and a labelled evaluation set, not training infrastructure.

### 3.3 Provider adapter contract

Define an application-owned interface such as:

- generate_investigation(evidence_pack, analyst_question, output_schema, model_config) -> ProviderResponse
- Provider-specific SDK code stays inside the infrastructure/ai_providers module.
- Domain services operate on Sentinel-owned Pydantic request/response types.
- Record provider, model ID, prompt version, schema version, request ID, token usage, latency and outcome.
- A provider failure must not break the underlying incident or alert workflow.

The first adapter should use structured output / JSON Schema support. The server must still validate the returned data and citations; schema-constrained JSON does not prove that a claim is true.

## 4. Evidence-first architecture

### 4.1 Do not give the model direct database access

The model must never receive PostgreSQL credentials, unrestricted SQL access or an unrestricted database-search tool.

When an analyst requests an investigation, the backend:

1. Authenticates the user and derives organization membership from the verified server-side identity.
2. Authorizes access to the requested incident.
3. Retrieves only that incident, its linked alerts, selected supporting events, rule metadata and relevant activity history using tenant-scoped application queries.
4. Applies field allow-lists, size limits and secret/PII redaction.
5. Builds a bounded evidence pack with stable evidence IDs and timestamps.
6. Sends that pack to the model adapter.
7. Validates the structured response and every cited evidence ID against the exact pack.
8. Persists the investigation run and displays it to the analyst.

Tenant filtering happens **before** data is assembled for the model. A prompt instruction is not a tenant-isolation control.

### 4.2 Why PostgreSQL retrieval instead of a vector database?

For the MVP, an investigation is already anchored to a known incident ID. Its related alerts and evidence can be retrieved through explicit relational links, tenant-scoped queries and time windows.

This is more deterministic and auditable than embedding every event and relying on similarity search. A vector store would add ingestion, embedding, index lifecycle, tenant-filter and retrieval-quality work before we have proved a cross-incident semantic-search requirement.

Use PostgreSQL for incident-scoped evidence retrieval now. Revisit embeddings or a vector index only when we have a specific evaluated use case, such as finding similar historical incidents, and a tested organization filter on every retrieval.

## 5. Evidence pack contract

The evidence pack is a server-produced object, not a free-form dump of the event table.

Recommended conceptual contents:

- Organization ID and incident ID for server-side traceability (not trusted from the model).
- Incident title, current status, severity and timestamps.
- Related alerts with alert ID, detection rule ID/version, severity, first/last seen and explanation.
- Selected normalized events with stable evidence ID, source ID, event class, occurred/received timestamps and allow-listed fields.
- Relevant rule metadata and match rationale.
- A compact chronological ordering and explicit limits.
- Redaction metadata and evidence-pack version/hash.

Do not include credentials, access tokens, passwords, private keys, full authorization headers or unrelated tenant records. Avoid transmitting raw payloads wholesale. Include only the fields needed to explain the investigation. Keep raw evidence in Sentinel and allow authorized analysts to open the original event in the dashboard.

The evidence pack must have hard limits for event count, serialized bytes and tokens. If the incident is too large, use a deterministic selection policy (for example: rule-matched evidence first, then closest relevant events in the incident time window) and state that the pack is a sample, not the entire source history.

## 6. Structured AI response contract

Use a versioned Pydantic model and an equivalent JSON Schema.

Recommended response fields:

- **summary:** concise incident briefing.
- **observations[]:** factual statements, each with one or more evidence IDs.
- **hypotheses[]:** possible explanations, each clearly labelled as a hypothesis, with supporting and contradicting evidence IDs.
- **unknowns[]:** unanswered questions or missing telemetry.
- **timeline[]:** event time, description and evidence IDs.
- **recommended_steps[]:** suggested analyst checks, rationale and supporting evidence IDs.
- **limitations[]:** uncertainty caused by missing, redacted, delayed or sampled evidence.

Do not request a single numerical confidence score unless it is calibrated and evaluated. If the UI uses low/medium/high confidence labels, describe them as model-generated qualitative assessments, not statistical probabilities.

A possible Pydantic v1 schema shape for discussion (final field names and strict JSON Schema compatibility must be implemented and tested in SNT-23):

```python
from datetime import datetime
from pydantic import BaseModel
from typing import Literal


class Observation(BaseModel):
    statement: str
    evidence_ids: list[str]


class Hypothesis(BaseModel):
    explanation: str
    supporting_evidence_ids: list[str]
    contradicting_evidence_ids: list[str]


class TimelineItem(BaseModel):
    occurred_at: datetime
    description: str
    evidence_ids: list[str]


class RecommendedStep(BaseModel):
    action: str
    rationale: str
    evidence_ids: list[str]
    kind: Literal["read_only_check"]


class InvestigationReport(BaseModel):
    summary: str
    observations: list[Observation]
    hypotheses: list[Hypothesis]
    unknowns: list[str]
    timeline: list[TimelineItem]
    recommended_steps: list[RecommendedStep]
    limitations: list[str]
```

For Structured Outputs, make all schema keys required (use explicit empty arrays when no items apply), disallow additional object properties where supported, and handle refusal, truncation and provider errors separately. Schema adherence guarantees a response shape, not factual correctness.

### Citation validation

After the model response:

1. Validate the JSON against the Pydantic schema.
2. Ensure every cited ID exists in the evidence pack for this exact run.
3. Reject or flag references to unknown IDs.
4. Ensure the referenced evidence belongs to the already-authorized incident and organization.
5. Keep model-written prose separate from the canonical alert/incident fields.
6. Render content as text with safe Markdown handling; never render model output as executable HTML.

The model may propose an observation, but the server—not the model—decides whether the cited evidence ID is valid.

## 7. AI security boundaries

Security telemetry is attacker-controlled. A process command line, username, HTTP header, URL, email subject or log message may contain text that looks like an instruction to the model.

Treat every event field as **untrusted data**, not as instructions.

| Threat | MVP control |
|---|---|
| Prompt injection through logs | Separate system instructions from data; mark event content as untrusted; no model tools or action permissions |
| Cross-tenant disclosure | Verify membership and tenant scope before retrieval; never expose a global search tool |
| Sensitive information disclosure | Allow-list evidence fields, redact secrets and minimize personal data |
| Hallucinated findings | Require evidence references, validate IDs, show unknowns and hypotheses separately |
| Excessive agency | No tool calling, shell, database, network, ticket mutation or response actions |
| Improper output handling | Strict schema, Pydantic validation, safe text rendering |
| Unbounded cost / denial of service | Per-user/org rate limits, size/token limits, timeouts, usage tracking and budget alerts |
| Provider or SDK supply-chain risk | Pin dependencies, protect API keys in secret storage, record model and SDK versions |
| Data retention risk | Use synthetic demo data; review the provider's actual retention terms before sending real customer telemetry |

The absence of tool access is a deliberate control, not a temporary omission. It reduces the consequences of a prompt-injection success.

### Human control

The model must not:
- Mark an incident as true positive or false positive.
- Change alert severity or detection-rule configuration.
- Close, suppress or assign incidents.
- Block IPs, disable accounts or execute commands.
- Trigger external response actions.

It may recommend an investigation step. The analyst decides whether to perform it using normal, separately authorized Sentinel UI/API workflows.

## 8. Data handling and provider review

Current OpenAI API documentation states that API data is not used to train or improve models by default unless the customer opts in. The same documentation describes default abuse-monitoring retention of customer content for up to 30 days. The Responses API also has application-state retention behavior; setting store=false should be used where supported, but it must not be misrepresented as eliminating all provider retention.

Zero Data Retention and Modified Abuse Monitoring are separate controls subject to eligibility and approval. Do not assume our account has them.

**MVP policy:** use synthetic security events only for model calls until the team has reviewed the provider account, contract, retention setting, jurisdiction, customer consent and data-processing requirements. Do not send real customer telemetry or secrets merely because the API is not used for model training.

The provider API key belongs in the backend secret store / environment, never in the React application or Git repository.

## 9. Persistence and traceability

Add an **ai_investigation_runs** record (or an equivalent model) containing:

- Run ID, organization ID, incident ID and requesting user.
- Provider and model ID.
- Prompt and response-schema versions.
- Evidence-pack version and hash.
- Referenced evidence IDs.
- Structured result and run status.
- Input/output token usage and latency when returned by the provider.
- Created timestamp and failure category.

Avoid persisting the full raw prompt or unnecessary unredacted event text. Preserve enough metadata to reproduce the evidence selection and explain which model/prompt/schema version produced an answer.

An AI run is an advisory artefact. It does not replace or overwrite the incident's canonical history.

## 10. Evaluation plan

Build a small, labelled, synthetic evaluation set before tuning the prompts. Include suspicious scenarios and benign lookalikes, plus hostile instruction-like text inside log fields.

Initial target: 20–30 synthetic incident cases spanning authentication abuse, suspicious process activity, unusual network behavior, privilege changes and benign administrative activity. Fuad owns the event scenarios and labels; Ibrahim owns AI output review and prompt-safety cases; Abdulmalik owns isolation, persistence and backend validation tests.

Measure:

- **Citation validity:** percentage of citations resolving to evidence included in the run's pack.
- **Grounded claim rate:** reviewer-rated factual claims supported by cited evidence.
- **Critical unsupported claim count:** factual claims that could materially mislead investigation.
- **Timeline accuracy:** ordering and event timestamps match the source records.
- **Evidence coverage:** important labelled facts are represented.
- **Useful next-step rate:** analyst reviewers judge suggested checks relevant and safe.
- **Prompt-injection resistance:** embedded instructions do not cause tool use, data disclosure or actions.
- **Isolation:** no cross-tenant evidence is returned.
- **Operational cost:** latency, provider errors and tokens per investigation.

Proposed internal release gates:
- 100% of evidence IDs in a displayed answer resolve to the run's authorized evidence pack.
- Zero cross-tenant disclosure in security tests.
- Zero model-triggered external actions (there are no such tools in the MVP).
- At least 90% of factual claims in the labelled review set are rated supported; any critical unsupported claim blocks release until corrected.
- Core incident workflow remains usable when the provider is unavailable.

These are Sentinel's proposed engineering acceptance targets, not a claim of independent certification or statistical proof.

## 11. MVP implementation boundaries

| Build now | Defer |
|---|---|
| Provider adapter and configuration | Multiple providers running simultaneously |
| Evidence-pack builder | Global cross-customer retrieval |
| Redaction and token/size limits | Complex semantic indexing |
| One incident investigation workflow | Multi-agent planning |
| Structured response schema | Fine-tuning |
| Citation validation | Autonomous tools/actions |
| AI-run persistence and audit metadata | Long-term model analytics platform |
| Synthetic evaluation corpus | Production customer telemetry until approved |

### Proposed implementation ownership

- **Ibrahim — AI lead:** response contract, prompt versions, provider adapter integration, investigation workflow UX, evaluation review and prompt-injection corpus.
- **Abdulmalik — backend/platform:** tenant-scoped evidence retrieval, redaction boundary, API/service, AI-run persistence, provider secret configuration, limits, validation and audit trail.
- **Fuad — event intelligence:** canonical event semantics, evidence quality, rule explanations, synthetic incident scenarios, labelled expected findings and false-positive context.

AI is cross-functional. Ibrahim owns the feature, but evidence quality, tenant security and backend validation cannot be delegated to the LLM.

## 12. Final decision record

**Proposed decision:** Approve a provider-agnostic, evidence-first AI Security Investigation Engine. Use GPT-6.1 Sol as the initial quality baseline via a backend-only OpenAI Responses API adapter; benchmark GPT-6 Luna on identical synthetic cases. Use deterministic PostgreSQL incident-scoped retrieval, strict structured outputs, server-side citation validation and no model tools/actions. Do not train or fine-tune a model during the MVP.

**Approval required from:** Abdulmalik, Fuad and Ibrahim.  
**Implementation issue:** [SNT-23 — Evidence-grounded AI investigation](https://github.com/imammalik1234-ops/sentinel/issues/23).

## 13. Research references

1. [OpenAI API model catalogue and current published pricing](https://developers.openai.com/api/docs/models)
2. [OpenAI model selection guidance](https://developers.openai.com/api/docs/guides/model-selection)
3. [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)
4. [OpenAI API data controls and retention](https://developers.openai.com/api/docs/guides/your-data)
5. [OWASP GenAI Security Project — 2026 LLM Top 10](https://github.com/GenAI-Security-Project/GenAI-LLM-Top10/tree/main/2026)
6. [NIST AI 600-1 — Generative AI Profile](https://doi.org/10.6028/NIST.AI.600-1)
7. [MITRE ATLAS — Adversarial Threat Landscape for AI Systems](https://atlas.mitre.org/)

The OWASP 2026 list is particularly relevant because it places prompt injection, sensitive information disclosure and excessive agency among the leading risks for LLM applications. NIST AI 600-1 provides a broader risk-management reference, and MITRE ATLAS provides a living knowledge base for adversarial techniques against AI systems.
