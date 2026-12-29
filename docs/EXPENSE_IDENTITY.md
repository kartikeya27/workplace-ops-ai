# Signed-in expense reviews

Use this stack to submit fictional expenses, verify who can see them and require a different person to approve them. It uses a separate Compose project and PostgreSQL volume. The existing simulations on ports 8000 and 8010 keep their own data. There is no payment integration.

## Start on a Mac

Open Docker Desktop and Ollama. Activate the project virtual environment and run the following commands from the project root. Leave ports 8011 and 8188 available.

```bash
python -m scripts.identity start --live
python -m scripts.identity accounts
open http://127.0.0.1:8011/expenses
```

The first build downloads Keycloak and the application dependencies. For the offline classifier, omit `--live`. Use the exact address above. The browser visits Keycloak on localhost port 8188 for sign-in. Keep the terminal passwords private. They are random, local to this checkout and saved in the ignored file `artifacts/identity/accounts.json`.

| Account | Role | Permitted actions |
|---|---|---|
| alice, ben | Employee | Submit and view their own claims, start their drafts, cancel their open work and inspect their own history, metrics and audit records. |
| riley | Reviewer | All employee actions for their own claims. Read other employees’ reviewable and decided claims, then approve or reject eligible claims submitted by someone else. |
| sam | Administrator | Inspect all claims, including drafts, metrics and audit events. No submission, cancellation, approval or rejection. |

## Verify the separation of duties

1. Sign in as **alice**. Select **Train fare**, give it a new receipt such as `ACCESS-001` and select **Queue review**. Wait for **Ready for human review**. Alice has no approval button.
2. Use **Sign out** and confirm the Keycloak logout. Sign in as **ben**. Alice’s claim should be absent.
3. Sign in as **riley**. Select Alice’s claim under **Review queue and history**. Select **Approve locally**. Submit a separate fare using a fresh reference. Riley cannot decide that claim.
4. Sign in as **sam**. Open Alice’s claim and select **Audit log**. The submission and decision events show distinct account names and subjects. Worker events have no human subject.

Repeat the steps with new receipt references. The shared receipt check prevents duplicate approvals across accounts. It reveals that a matching approval exists without identifying the other claimant.

Run `python -m scripts.identity status` to inspect the services. Run `python -m scripts.identity stop` to stop this project and retain the ledger. Use `start --live` to reopen it.

## Implementation and tests

[The expense API](../workplace_ops/durable/identity.py) uses authorization code flow with PKCE and a single-use sign-in state. It verifies the ID token signature against Keycloak’s public keys and checks issuer, audience, authorized party, expiry and nonce. The browser receives an opaque HttpOnly session cookie. The app checks origin and a per-session CSRF value on writes. The server binds decisions to the signed subject. A caller-supplied reviewer label is rejected. The [ledger](../workplace_ops/durable/ledger.py) checks ownership and role before returning data or committing a decision. Access restrictions apply before history limits and metrics aggregation.

The [browser test](../scripts/check_identity.py) uses a fresh Compose project in CI, signs in as all four users and exercises a direct self-approval request. It uses the offline classifier with real PostgreSQL, Redis and MCP. It creates synthetic claims and one local approval. The [integration suite](../tests/test_expense_workers.py) checks invalid tokens, stale sign-in state, request replay, hidden records, forged identity fields, CSRF and logout.

## Local boundaries

Use fictional data only. Keycloak runs in development mode over loopback HTTP. The realm has fixed demo subjects so that the same accounts retain ownership after restart. Sessions live in one API process for at most 15 minutes. Restarting that process clears them. Role changes take effect at the next login. The administrator is an audit reader, with no Keycloak administration privileges. This configuration does not provide production TLS, external identity provisioning, tenant isolation, remote session revocation or a tamper-proof audit store.
