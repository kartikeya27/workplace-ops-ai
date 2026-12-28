# Security model, safety boundaries, and limitations

## Existing protections

- Fully fictional test data (`@example.test` mailboxes); no cloud permissions or production secrets needed.
- Application is started on `127.0.0.1:8000` by the native Python command. Docker publishes only to host loopback.
- There is **no** remote MDM, identity, mail, or calendar write integration.
- Native model requests use `127.0.0.1:11434`. The optional [Docker Desktop overlay](BACKGROUND_REVIEWS.md#use-ollama-on-docker-desktop-for-mac) lets expense workers contact `host.docker.internal:11434`. The expense planner sends a scrubbed fictional description and accepts only a constrained tool name. Ticket summaries stay offline in the Compose demo.
- AI model output cannot approve a proposal or trigger a device/calendar action.
- The expense worker launches a fixed local MCP subprocess with three spending checks. It validates tool names, schemas, annotations and returned decisions. The local process still runs as the worker’s operating system user. Only run trusted project code.
- Optional Jaeger tracing records operation names, timing and selected metadata. The unauthenticated viewer binds to loopback. Use synthetic transactions only.
- Routing is deterministic, traceable, and uses an explicit on-duty table with a manual fallback.
- Proposals are unique per ticket; repeated approvals are idempotent.
- Evidence snapshot SHA-256 verification detects file modification relative to its recorded digest.
- Input validation for the demonstration approver name; dashboard HTML escapes displayed text.
- Tests cover important routing, approval, evidence and dry-run properties.

## NOT provided — do not deploy publicly

- Enterprise identity provisioning or authorization for the original simulators. The [Keycloak expense demo](EXPENSE_IDENTITY.md) on port 8011 enforces local roles and binds expense decisions to signed-in accounts.
- Proper data classification and strong PII redaction; the regex scrubber is **only best-effort**.
- Production HTTPS, a hardened reverse proxy, network segmentation, abuse limits or a secrets manager.
- Third-party delivery guarantees, production alerts, service objectives or high availability. The optional expense queue and metrics cover this local simulation only.
- Production-grade compliance reporting, immutable object storage, cryptographic signatures, third-party evidence attestation, approved frameworks or legal audit sufficiency.
- Robustness guarantees for arbitrary real inputs, production prompt-injection defenses or guaranteed factual summaries. The [routing evaluation](BENCHMARK.md) uses synthetic claims.
- Real Microsoft Graph, Jamf, Intune, Okta, Zoom, Duo or service desk adapters.
- Real email, endpoint policy, calendar, meeting or identity modifications.

## Production threat review checklist

| Threat | Example mitigation needed before production |
|---|---|
| Broad MDM permissions | Dedicated read-only principal for observation, separate narrowly scoped write executor |
| Privileged service accounts | Managed identity/OAuth, secret vault, rotation, least privilege |
| Model prompt injection | Structured tool outputs, content isolation, allowlisted tools, no direct writes, evals |
| Data exfiltration | Classification policy, consent, data minimization, sensitive-field scrubbing, logging policy |
| Double execution | Versioned approvals, idempotency keys, external transaction verification |
| Incorrect meeting updates | Inventory, organizer approval, pilot group, attendee reconciliation, rollback procedure |
| Incomplete audit | Scheduled collection, gap alerts, immutable retention and independent verification |
| Unauthorized local approval | Enterprise authentication, actor binding, RBAC, change-management approvals |

## Prompting model assist safely

The model receives only bounded fictional ticket fields, rule-based classification, curated KB guidance, and selected device facts. The generated draft is advisory and marked for human review. Even in this constrained local demo, model output can be inaccurate. Never put live user tickets or secrets into this example without an approved enterprise security design.
