# Windows Security and Sysmon Telemetry Mapping v1

**Status:** Research specification; not an implementation contract yet  
**Date:** 17 December 2026  
**Scope:** Windows Security Event Log events 4624/4625 and Sysmon events 1/3/22  
**Purpose:** Define a field-level mapping into Sentinel's existing event envelope and a proposed normalized representation.

> This document is a design proposal. It does not modify the ingestion API, event schema, database, worker, or detection implementation. Native event payloads and configuration must be validated against representative records from the exact Windows and Sysmon versions used in the lab.

## 1. Executive summary

The first practical source combination to validate is:

- **Windows Security** for authentication events 4624 (successful logon) and 4625 (failed logon).
- **Sysmon** for Event ID 1 (process creation), 3 (network connection) and 22 (DNS query).

This covers Sentinel's three existing event classes: `authentication`, `process` and `network`. Sysmon is observational telemetry, not a detection verdict. A single event must not automatically be treated as malicious.

The source combination provides useful correlation keys:

- Host identity and native event provenance.
- Windows account SID and host-scoped logon session ID.
- Sysmon ProcessGuid and ParentProcessGuid.
- Process ID as supporting context, not a globally stable process identity.
- Source timestamps and native event record identifiers.

**Important event-contract gap:** Sysmon Event ID 3 records a process-associated network connection. It does not provide a firewall allow/deny decision. Sentinel's current network event types include `network.connection.allowed` and `network.connection.denied`, but no neutral observed-connection type. Do not map Event ID 3 to either outcome. The event vocabulary/versioning must be decided before implementation.

## 2. Existing Sentinel contract constraints

The current `docs/EVENT_CONTRACT.md` defines a strict source envelope:

- `schema_version` is exactly `1.0`.
- `external_event_id` is required and scoped to authenticated source and organization.
- `event_class` is one of `authentication`, `process`, or `network`.
- `event_type` must be allowlisted for its class.
- `occurred_at` must be RFC 3339 with an explicit offset.
- `payload` is an extensible JSON object.
- The source must not submit tenant/source identity or Sentinel-managed timestamps/IDs.
- The ingestion service preserves the submitted envelope as raw payload; normalization is a separate worker responsibility.

Current allowlisted types:

| Class | Existing event types |
|---|---|
| authentication | `authentication.login.succeeded`, `authentication.login.failed`, `authentication.mfa.failed` |
| process | `process.started`, `process.terminated` |
| network | `network.connection.allowed`, `network.connection.denied`, `network.dns.query` |

Current examples are intentionally generic. This mapping proposal adds native Windows/Sysmon provenance inside the payload; it does not add native fields to the top-level envelope.

## 3. Native event metadata common to Windows Event Log

Both Windows Security and Sysmon events are represented using Windows Event Log metadata. Preserve the following values when present:

| Native XML location | Proposed normalized field | Requirement | Notes |
|---|---|---:|---|
| `System/Provider/@Name` | `source.provider` | Required | Example: `Microsoft-Windows-Security-Auditing` or `Microsoft-Windows-Sysmon`. |
| `System/Provider/@Guid` | `source.provider_guid` | Optional | Preserve as string. |
| `System/EventID` | `source.event_code` | Required | Integer, but retain the original string in raw payload. |
| `System/Version` | `source.event_version` | Optional | Native event schema version; not the Sentinel schema version. |
| `System/Channel` | `source.channel` | Required | For example `Security` or `Microsoft-Windows-Sysmon/Operational`. |
| `System/Computer` | `host.name` | Required if populated | Preserve the exact source host value. |
| `System/TimeCreated/@SystemTime` | `occurred_at` | Required | UTC timestamp. Convert to RFC 3339 with `Z`; do not use collector receipt time. |
| `System/EventRecordID` | `source.record_id` | Required if populated | Record identifier within a channel/log. It can reset when a log is cleared or recreated; do not use it alone as a globally stable ID. |
| `System/Correlation/@ActivityID` | `source.activity_id` | Optional | Preserve as source metadata; do not assume it exists or joins all related events. |
| forwarding metadata | `source.forwarding` | Optional | Keep collector/forwarding metadata separate from original event origin. |

The Windows Event Log schema defines Provider, EventID, EventRecordID, Channel, Computer, Correlation and TimeCreated as distinct System properties. The original event should be preserved, including provider, channel and event version.

### 3.1 Source identity and external event ID

The authenticated Sentinel source credential determines `organization_id` and `source_id`; these must never be accepted from the event payload.

The collector/adapter should create a deterministic, source-scoped `external_event_id`. Candidate inputs:

- Stable source/host identifier known to the collector.
- Provider name or GUID.
- Channel.
- EventRecordID.
- Event timestamp.
- Native EventID and version.

Do not use EventRecordID alone: record IDs are channel-local and can reset after log maintenance. If the collector can detect log generation/reset, include a log-generation identifier. The exact ID construction must be implemented and tested for replay stability.

## 4. Windows Security mappings

### 4.1 Event 4624 — successful logon

**Native meaning:** A logon session was created on the destination computer. The event is generated on the computer that was accessed.

**Sentinel envelope proposal:**

- `event_class`: `authentication`
- `event_type`: `authentication.login.succeeded`
- `occurred_at`: `System/TimeCreated/@SystemTime`

| Native EventData field | Proposed canonical field | Requirement | Mapping/handling |
|---|---|---:|---|
| `TargetUserSid` | `user.id` | Conditional | Use as stable account identifier when it is a real SID. Treat `S-1-0-0` or missing as unknown/null, not as a user identity. |
| `TargetUserName` | `user.name` | Conditional | Preserve attempted/target account name. |
| `TargetDomainName` | `user.domain` | Optional | Preserve domain/computer scope separately from username. |
| `TargetLogonId` | `authentication.session_id` | Optional | Preserve hex string. Scope it to the source host; do not treat it as globally unique. |
| `LogonType` | `authentication.logon_type` | Optional | Parse integer only if valid; retain native value. |
| `LogonProcessName` | `authentication.logon_process` | Optional | Preserve. |
| `AuthenticationPackageName` | `authentication.package` | Optional | Preserve (e.g. Negotiate/Kerberos/NTLM). |
| `WorkstationName` | `source.host_name` | Optional | May be absent depending on authentication context/protocol. |
| `IpAddress` | `source.ip` | Optional | Normalize empty, dash and unspecified values to null; preserve loopback as loopback. |
| `IpPort` | `source.port` | Optional | Parse valid integer; 0 may be used for interactive logons and must not be interpreted as a remote TCP client port. |
| `LogonGuid` | `authentication.logon_guid` | Optional | Preserve. All-zero GUID means no useful join key. |
| `ProcessId` | `process.pid` | Optional | Source process ID; hexadecimal parsing must be explicit. |
| `ProcessName` | `process.executable.path` | Optional | Preserve native path. |
| `ElevatedToken` | `authentication.elevated_token` | Optional | Preserve native value; decode localized message tokens only through versioned lookup tables. |

**Important caveats:**

- 4624 is a successful logon, not proof that the activity was benign or authorized.
- The event is generated on the destination computer.
- Source IP, source port and workstation fields are context-dependent and may be absent.
- Keep the event's native version because the 4624 field set changed across event versions.

### 4.2 Event 4625 — failed logon

**Native meaning:** A logon failure. It is generated on the computer where the logon attempt occurred.

**Sentinel envelope proposal:**

- `event_class`: `authentication`
- `event_type`: `authentication.login.failed`
- `occurred_at`: `System/TimeCreated/@SystemTime`

| Native EventData field | Proposed canonical field | Requirement | Mapping/handling |
|---|---|---:|---|
| `TargetUserSid` | `user.id` | Conditional | Often unresolved/NULL SID for an invalid account; do not fabricate an account ID. |
| `TargetUserName` | `user.name` | Conditional | Preserve attempted account name even if SID is unresolved. |
| `TargetDomainName` | `user.domain` | Optional | Preserve. |
| `LogonType` | `authentication.logon_type` | Optional | Parse integer when valid. |
| `Status` | `authentication.status` | Optional | Preserve NTSTATUS string; normalize case only in a derived field if needed. |
| `SubStatus` | `authentication.sub_status` | Optional | Preserve; useful to distinguish causes. |
| `FailureReason` | `authentication.failure_reason` | Optional | Preserve native message token and decode separately if locale-aware resources are available. |
| `LogonProcessName` | `authentication.logon_process` | Optional | Preserve. |
| `AuthenticationPackageName` | `authentication.package` | Optional | Preserve. |
| `WorkstationName` | `source.host_name` | Optional | May be absent. |
| `IpAddress` | `source.ip` | Optional | Normalize missing/dash/unspecified values to null; retain loopback values. |
| `IpPort` | `source.port` | Optional | Parse valid integer; zero is not evidence of a remote TCP source port. |
| `ProcessId` | `process.pid` | Optional | Parse hexadecimal carefully. |
| `ProcessName` | `process.executable.path` | Optional | Preserve. |

**Important caveats:**

- 4625 is not necessarily malicious. Mistyped passwords, expired accounts, service failures and unavailable domain controllers can generate failures.
- Preserve Status and SubStatus separately. Do not collapse them into a single generic failure reason.
- The attempted account name may be present while SID is `S-1-0-0`; use an unresolved-account representation, not a false stable identity.
- Repeated failures must be evaluated against account, host, logon type, source address, time window and benign service/application behaviour.

## 5. Sysmon mappings

Sysmon events are observational telemetry, not alerts or verdicts. The Sysmon Operational channel is `Microsoft-Windows-Sysmon/Operational`; Sysmon timestamps are UTC.

### 5.1 Event ID 1 — process creation

**Native meaning:** Detailed process creation information, including process identity, parent process, command line, hashes and user/logon context.

**Sentinel envelope proposal:**

- `event_class`: `process`
- `event_type`: `process.started`
- `occurred_at`: Sysmon `UtcTime` when present; cross-check against System TimeCreated.

| Native EventData field | Proposed canonical field | Requirement | Mapping/handling |
|---|---|---:|---|
| `UtcTime` | `occurred_at` | Required | Parse as UTC. Compare with System TimeCreated; document any discrepancy. |
| `ProcessGuid` | `process.guid` | Strongly required | Primary process correlation key; retain exact GUID string. |
| `ProcessId` | `process.pid` | Required | Integer if valid; supplementary to ProcessGuid. |
| `Image` | `process.executable.path` | Required | Full image path. |
| `CommandLine` | `process.command_line` | Optional/sensitive | Treat as untrusted and sensitive; it may contain secrets or personal data. Apply access controls and redaction policy. |
| `CurrentDirectory` | `process.working_directory` | Optional | Preserve if available. |
| `User` | `user.name` and/or `process.user` | Optional | Parse carefully; do not claim it is a SID unless a SID is separately available. |
| `LogonGuid` | `authentication.logon_guid` | Optional | Useful cross-event join when non-zero and host-scoped. |
| `LogonId` | `authentication.session_id` | Optional | Preserve hex string; scope to same host. |
| `IntegrityLevel` | `process.integrity_level` | Optional | Preserve native value; do not infer privilege solely from display text. |
| `Hashes` | `process.hashes[]` | Optional | Parse algorithm=value pairs; preserve original string and only accept known algorithms/valid digest lengths. |
| `ParentProcessGuid` | `process.parent.guid` | Optional | Parent process correlation key. |
| `ParentProcessId` | `process.parent.pid` | Optional | Supplementary; can be reused. |
| `ParentImage` | `process.parent.executable.path` | Optional | Preserve. |
| `ParentCommandLine` | `process.parent.command_line` | Optional/sensitive | Treat as sensitive and untrusted. |
| `ParentUser` | `process.parent.user_name` | Optional | Preserve; not a stable identity by itself. |
| `FileVersion`, `Description`, `Product`, `Company`, `OriginalFileName` | `process.file.*` | Optional | Retain useful file metadata without assuming it proves publisher authenticity. |
| `TerminalSessionId` | `process.terminal_session_id` | Optional | Preserve as native context. |

ProcessGuid is preferred for process identity. PID alone is never a global key because it can be reused. Include the host/sensor identity when constructing a correlation key.

### 5.2 Event ID 3 — network connection

**Native meaning:** TCP/UDP network connection initiated by a process. This event is disabled by default and must be deliberately enabled in the Sysmon configuration. It can generate substantial volume.

**Sentinel class:** `network`.

**Contract blocker:** The current Sentinel contract has only `network.connection.allowed` and `network.connection.denied`. Sysmon Event ID 3 describes a connection event and does not establish a firewall allow/deny verdict. Do not map it to either existing value.

**Required contract decision:** add a neutral type such as `network.connection.observed` under a properly versioned event schema, or define another explicit representation. This document recommends the neutral observed type for this source. No code change is authorized by this proposal.

| Native EventData field | Proposed canonical field | Requirement | Mapping/handling |
|---|---|---:|---|
| `UtcTime` | `occurred_at` | Required | UTC timestamp. |
| `ProcessGuid` | `process.guid` | Strongly preferred | Join to Event ID 1 on the same host. |
| `ProcessId` | `process.pid` | Optional | Supplementary only. |
| `Image` | `process.executable.path` | Optional | Native image path. |
| `User` | `user.name` | Optional | Preserve; do not infer SID. |
| `Protocol` | `network.transport` | Required | Normalize TCP/UDP only when recognized; retain native value. |
| `Initiated` | `network.direction_context` | Optional | Preserve native boolean/string; define semantics against Sysmon version before mapping to inbound/outbound. |
| `SourceIsIpv6` | `network.source.is_ipv6` | Optional | Boolean if present. |
| `SourceIp` | `source.ip` | Required if populated | Validate IP; preserve raw native field. |
| `SourceHostname` | `source.hostname` | Optional | Preserve DNS-derived/native hostname as observed, not as verified identity. |
| `SourcePort` | `source.port` | Optional | Integer within 0–65535. |
| `DestinationIsIpv6` | `network.destination.is_ipv6` | Optional | Boolean if present. |
| `DestinationIp` | `destination.ip` | Required if populated | Validate IP. |
| `DestinationHostname` | `destination.hostname` | Optional | Treat as an observation, not authoritative identity. |
| `DestinationPort` | `destination.port` | Required if populated | Integer within 0–65535. |

Do not call this an allowed or denied connection. If a separate firewall source reports a decision, preserve that as a different source observation with its own event semantics.

### 5.3 Event ID 22 — DNS query

**Native meaning:** A process-issued DNS query. It is generated whether the query succeeds or fails and whether the result is cached or not.

**Sentinel envelope proposal:**

- `event_class`: `network`
- `event_type`: `network.dns.query`
- `occurred_at`: Sysmon `UtcTime`.

| Native EventData field | Proposed canonical field | Requirement | Mapping/handling |
|---|---|---:|---|
| `UtcTime` | `occurred_at` | Required | UTC timestamp. |
| `ProcessGuid` | `process.guid` | Strongly preferred | Join to Event ID 1 on same host. |
| `ProcessId` | `process.pid` | Optional | Supplementary only. |
| `Image` | `process.executable.path` | Optional | Preserve. |
| `User` | `user.name` | Optional | Preserve; not a stable account ID. |
| `QueryName` | `dns.question.name` | Required | Normalize case/terminal dot only in derived form; preserve original. |
| `QueryStatus` | `dns.response.status` | Optional | Preserve raw status; decode only through a documented parser. |
| `QueryResults` | `dns.answers.raw` | Optional | Preserve original string; parse into structured answers only with a tested parser. |

DNS queries can contain sensitive internal hostnames or user activity. Access control and retention should be considered.

## 6. Correlation rules and confidence

| Correlation | Join key | Confidence | Constraints |
|---|---|---|---|
| Sysmon process creation → Sysmon network connection | Host/sensor + ProcessGuid | High | Same endpoint and same ProcessGuid. |
| Sysmon process creation → Sysmon DNS query | Host/sensor + ProcessGuid | High | Same endpoint and same ProcessGuid. |
| 4624 successful logon → Sysmon process creation | Host + LogonId, optionally LogonGuid | Medium–high | Logon IDs are host-scoped; all-zero LogonGuid is unusable. Verify event semantics and session lifetime. |
| 4625 failed logon → 4624 success | Host + account SID/name + source context + time | Medium | A failed attempt does not create the same successful logon session; do not join by LogonId. |
| Event 4624/4625 → Sysmon process | Host + account identity + time; logon context where available | Medium/low | Do not treat username/time proximity as proof. |
| Process ID only | Host + PID + bounded time | Low | PID reuse makes this unsuitable as a primary join. |

Correlation must expose its basis and confidence. A timeline may show events as temporally related without asserting causation.

## 7. Missing-data and normalization policy

1. **Do not invent values.** Missing, empty, dash, unresolved or unsupported native fields become null/unknown in normalized data.
2. **Preserve raw input.** Keep the validated original source event unchanged in `raw_payload`; place derived fields in `normalized_payload`.
3. **Track mapping status.** A normalized record should indicate mapping version and whether it is complete, partial or rejected.
4. **Do not over-coerce.** Parse timestamps, integer fields, IP addresses, booleans and hashes with explicit validation. Preserve original strings for traceability.
5. **Preserve native versions.** Windows Event Version and Sysmon version/configuration metadata are separate from Sentinel schema version.
6. **Treat source values as untrusted.** Hostnames, usernames, command lines, file paths, DNS names and all other payload fields may be attacker-controlled.
7. **Separate event occurrence from ingestion.** Use native source time for `occurred_at`; Sentinel sets `received_at` itself.
8. **Bound payloads.** Respect the current batch/event/payload limits and reject invalid data through the existing ingestion contract.
9. **No severity from source logs.** Source events do not assign Sentinel alert severity. A deterministic detection rule assigns severity later.
10. **No silent lossy mapping.** Unknown native fields remain in raw payload; mapping omissions are documented and observable.

## 8. Sensitive data handling

The following fields require special treatment:

| Field family | Risk | Proposed control |
|---|---|---|
| CommandLine / ParentCommandLine | May contain credentials, tokens, internal paths or personal data | Restrict raw access; define redaction for normalized views and AI evidence packs; never log whole values. |
| Usernames and SIDs | Identity / personal data | Tenant-scoped access; minimize display and export. |
| Internal IPs and hostnames | Internal network topology | Tenant-scoped access; limit sharing/export. |
| DNS query names | May expose internal naming or user activity | Tenant-scoped access; consider retention and evidence-pack minimization. |
| Process hashes and paths | Can reveal software inventory | Treat as organizational telemetry; control export. |

Do not discard the original evidence silently to redact the display. Keep raw evidence under stricter access controls and derive redacted views for analyst display or external model use.

## 9. Collection and lab approach

### 9.1 First stage: offline fixtures

Before collecting from any live endpoint:

- Create representative XML/EVTX-derived fixture records for 4624, 4625, Sysmon 1, 3 and 22.
- Include multiple Windows Event/Sysmon versions where field variations matter.
- Include missing optional fields, NULL/unknown SIDs, dash values, IPv4, IPv6, loopback, failed DNS, process termination and PID reuse examples.
- Replay through a test adapter or fixture loader into an isolated Sentinel test environment.
- Verify deterministic external event IDs, replay deduplication, UTC timestamps and raw preservation.

Fixtures must be synthetic or sanitized and clearly labelled. Do not use real employee/customer logs in the public repository.

### 9.2 Second stage: isolated Windows lab

Use a dedicated Windows virtual machine or disposable test endpoint, with a snapshot and no production credentials or customer data.

- Install Sysmon from Microsoft's official distribution source.
- Use a reviewed configuration that enables only necessary Event IDs.
- Enable the required Windows Advanced Audit Policy for logon auditing.
- Generate benign test logons and controlled process/DNS/network observations.
- Export selected events and compare them with fixture assumptions.
- Verify event loss, collection gaps and source timestamps.
- Remove or revert the test VM after the experiment.

Do not run adversarial tests on company, university, shared or production systems without explicit written authorization and a defined scope. Do not generate real malicious traffic or use real credentials for the initial validation.

### 9.3 Windows Event Forwarding

Windows Event Forwarding (WEF) is a collection/transport mechanism, not a Sentinel endpoint agent and not a normalizer. A Windows Event Collector can receive forwarded events using source-initiated or collector-initiated subscriptions. A separate adapter would still need to read selected events from the collector and submit them to Sentinel's authenticated ingestion endpoint.

For the initial lab, local event export/replay is simpler. Evaluate WEF only after the event mappings and ingestion adapter are tested.

## 10. Fixture matrix

| Fixture | Native event | Expected class/type | Critical assertions |
|---|---|---|---|
| `windows-security-4624.json` | Security 4624 | authentication / login.succeeded | Target SID/name, logon type, host, source IP where present, UTC source time |
| `windows-security-4625.json` | Security 4625 | authentication / login.failed | attempted name, unresolved SID handling, Status/SubStatus, source IP optional |
| `sysmon-1-process-create.json` | Sysmon 1 | process / process.started | ProcessGuid, PID, Image, ParentProcessGuid, hashes, sensitive command line |
| `sysmon-3-network-connect.json` | Sysmon 3 | network / **contract decision required** | ProcessGuid, protocol, addresses/ports; must not imply allow/deny |
| `sysmon-22-dns-query.json` | Sysmon 22 | network / dns.query | ProcessGuid, query name, status/results, failed/cached query cases |

## 11. Open decisions before implementation

1. **Network event vocabulary:** approve a new neutral type such as `network.connection.observed` and decide whether this requires a new event schema version. Do not mislabel Sysmon Event ID 3 as allowed/denied.
2. **Windows source identity:** decide whether a credential is issued per endpoint, per collector, or per organization/collector group. Prefer a stable, traceable source boundary; do not let an untrusted host field establish tenant identity.
3. **Canonical user identity:** determine how to represent SID, domain, local account and unresolved account identities without merging accounts with the same username on different hosts/domains.
4. **Host identity:** decide whether the canonical host ID comes from a provisioned endpoint identity or a controlled inventory mapping. Hostname alone is not guaranteed unique or stable.
5. **Sensitive command-line retention:** define raw access, display redaction, AI evidence-pack policy and retention.
6. **Event schema evolution:** define how the API will accept old and new event envelope versions during an additive event-type change.

## 12. Acceptance criteria for the mapping specification

This specification can be accepted for implementation planning when:

- Every mapped native field has a stated canonical destination and required/optional status.
- Missing values and native sentinels are handled without fabricated identities.
- EventRecordID is not used alone as a stable external ID.
- ProcessGuid is the primary Sysmon process join key; PID is supplementary.
- Windows logon IDs are host-scoped.
- Sysmon Event ID 3 is not misrepresented as firewall allow/deny.
- Sensitive fields have documented controls.
- Representative fixture records validate the mapping against real native XML from an isolated lab.
- The event type/schema-version decision is recorded before implementation.

## 13. References

### Microsoft Windows Security auditing

- [4624 — An account was successfully logged on](https://learn.microsoft.com/en-us/windows/security/threat-protection/auditing/event-4624)
- [4625 — An account failed to log on](https://learn.microsoft.com/en-us/windows/security/threat-protection/auditing/event-4625)
- [Windows Event schema: System properties](https://learn.microsoft.com/en-us/windows/win32/wes/eventschema-systempropertiestype-complextype)

### Microsoft Sysmon

- [Sysmon downloads and event reference](https://learn.microsoft.com/en-us/sysinternals/downloads/sysmon)
- [Understanding Sysmon events](https://learn.microsoft.com/en-us/windows/security/operating-system-security/sysmon/sysmon-events)

### Microsoft collection

- [Windows Event Collector](https://learn.microsoft.com/en-us/windows/win32/wec/windows-event-collector)
- [Source-initiated Windows Event Forwarding](https://learn.microsoft.com/en-us/windows/win32/wec/setting-up-a-source-initiated-subscription)
- [Using Windows Event Forwarding for intrusion detection](https://learn.microsoft.com/en-us/windows/security/operating-system-security/device-management/use-windows-event-forwarding-to-assist-in-intrusion-detection)

### Normalization reference (not a normative dependency)

- [Google SecOps Sysmon parser field mappings](https://docs.cloud.google.com/chronicle/docs/ingestion/default-parsers/windows-sysmon)

The Google parser reference is useful as an independent example of native-to-canonical field mapping. Sentinel should not copy its UDM schema wholesale.
