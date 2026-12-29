# Signed-in expense reviews

North and South are two fictional organizations. Each has its own expense history, reviewers, audit records, duplicate checks and metrics. Every approval requires another person. The demo never issues payments.

## Start on a Mac

Open Docker Desktop and Ollama. From the project root, activate the Python environment and run the following commands. If you already have the earlier signed-in demo running, use `python -m scripts.identity stop` first to recreate Keycloak with the new memberships. The stop command retains both database volumes.

```bash
source .venv/bin/activate
python -m scripts.identity start --live
python -m scripts.identity accounts
open http://127.0.0.1:8011/expenses
```

For the offline classifier, omit `--live`. Use the exact address above. The browser visits Keycloak on localhost port 8188 for sign-in. The other demos on ports 8000 and 8010 have separate data.

Keep the generated passwords private. The launcher reuses the original four accounts in `artifacts/identity/accounts.json` and creates `artifacts/identity/south-accounts.json` for the three new users. Git ignores both files. The organization beside your name comes from your signed-in account. Sign out and confirm the Keycloak logout before switching accounts.

| Role | North | South | Access inside the organization |
|---|---|---|---|
| Employee | alice, ben | maya | Submit, start drafts, cancel open work and see personal claims, metrics and audit events. |
| Reviewer | riley | leo | Employee access plus review of other employees’ eligible and decided claims. Reviewers cannot approve or reject their own claims. |
| Administrator | sam | zoe | Read-only access to every claim, including drafts, metrics and audit events. |

## Scan a receipt

The signed-in API image includes Tesseract. Docker installs it during the build. Use fictional receipts only.

1. Sign in as **alice** and choose **Scan sample**. The demo fills in a train fare and sends a generated PNG through the same scanner as an upload. Look for four **Match** results.
2. Choose **Queue review** and wait for **Ready for human review**. Leave the claim unapproved so you can repeat this test. An earlier approval of `RAIL-7284` in the same organization will trigger the duplicate check.
3. Change **Amount in JPY** from `6800` to `6900`. The preview should flag **Amount**. Choose **Queue review** again. Expect **Needs attention** with only **Receipt fields** in the evidence. The worker stops before the duplicate search, model call and policy check.

For your own test, use **Upload receipt**, enter the claim values and purchase date independently, then check the preview. Use a single printed PNG or JPEG with English labels on separate lines, up to 4 MiB, 12 megapixels and 6000 pixels per side. The sample uses these fields.

| Label | Printed value |
|---|---|
| Vendor | Sample Rail |
| Receipt | RAIL-7284 |
| Date | 2026-12-15 |
| Total | JPY 6,800 |

The API discards the image and raw OCR text. It stages the extracted fields and scan time in the organization's ledger for the submitter. The scan expires after 15 minutes and the next scan in that organization clears expired entries. Saving or submitting a claim copies the result into its record. The server compares the fields again when processing the claim and before approval.

OCR can misread a receipt. Matching fields do not establish authenticity. **Remove** detaches the scan from the form and restores the optional reference-only workflow. That path leaves the document unverified.

## Correct a mismatch

Only the submitter can confirm a correction. Inspect the printed receipt first. If OCR misread it or left a field unreadable, scan a clearer image in a new claim.

1. After the sample test, open the **¥6,900** entry under **My expenses** and choose **Review correction**. Check that the proposed amount is **¥6,800**. **Cancel** leaves both records untouched.
2. Choose **Confirm correction**. The app opens your existing ¥6,800 review. Check that the history still shows two entries for this sample and the model call count stays the same. Use **View original** to see the failed check and the new `correction_linked` audit event.
3. To exercise the other path, sign in as **maya** in South where the sample has no matching claim. Choose **Scan sample**, change the amount to `6900` **before** the first submission and choose **Queue review**. After it stops, review and confirm the correction. This time the worker checks the corrected amount, duplicate history and travel policy. **leo** can review the result.

The API accepts the original claim ID and version. It uses that claim’s saved receipt fields and purchase description, even after the temporary scan expires. The original amount, failed check and evidence remain intact. An exact match requires the same submitter, description, vendor, receipt number, date, amount and extracted fields in the same organization. A matching active review, claim awaiting a reviewer or approved claim can be reused. A new correction gets its own checks and still requires a different reviewer.

Confirmation and the audit link commit together. Retrying confirmation opens the linked claim. The original remains available under **Correction linked** in history. The browser test covers both paths and the database tests exercise concurrent confirmations.

## Try the same receipt in two organizations

Use fictional data. Choose **Train fare** and set the receipt reference after selecting the sample. If North already has an approved `ACCESS-001`, start at step 3. Otherwise pick an unused reference and use it throughout.

1. In North, submit as **alice**. Wait for **Ready for human review**. Alice cannot approve her own claim.
2. Sign in as **riley**. Select Alice’s claim under **Review queue and history** and choose **Approve locally**.
3. As **ben**, submit the same vendor and reference in North. **Duplicate search** stops the claim before any model call and hides the original claimant’s identity.
4. In South, submit the same fare as **maya**. It should reach **Ready for human review**. As **leo**, approve Maya’s claim.
5. As **zoe**, open **All reviews** and inspect the **Audit log**. Look for Maya’s submission and Leo’s approval. As **sam**, the matching approval belongs to Alice and Riley. Worker events have no human subject.

The reference appears as `ACCESS001` after normalization. A second attempt in South will also stop once Leo approves it. Pick a fresh reference for another run.

## How isolation works

The [sign-in service](../workplace_ops/durable/identity.py) verifies the Keycloak ID token, including its issuer, audience, authorized party, expiry and nonce. It requires exactly one recognized organization role. The server selects a fixed ledger from this membership. The request body cannot set the organization, submitter or reviewer. Authorization uses PKCE, single-use state, an HttpOnly session cookie, origin checks and a per-session CSRF value.

The [Compose project](../compose.identity.yaml) retains the original PostgreSQL volume for North. South has a separate PostgreSQL service and volume. Each worker uses one ledger and one logical Redis database. North uses database 0 and South uses database 1. A persistent organization marker prevents an API or worker from starting on a ledger bound to a different organization. The [ledger](../workplace_ops/durable/ledger.py) also checks the account’s membership and role, filters before pagination or aggregation and verifies ownership at decision time.

The [browser check](../scripts/check_identity.py) signs in all seven users through Keycloak in CI with real PostgreSQL, Redis and MCP and the offline classifier. It checks both approvals, the North duplicate, hidden claim and audit URLs, self-approval denial and logout. The [integration suite](../tests/test_expense_workers.py) also reuses a request ID across organizations, checks forged tenant fields and cross-organization decisions, and exercises ledger restarts.

## Local boundaries

Run `python -m scripts.identity status` to inspect the services. Use `python -m scripts.identity stop` to shut down the signed-in demo while preserving both ledgers.

Keycloak runs in development mode over loopback HTTP with fixed demo subjects. The API is trusted with both database connections. Both organizations share the API process, Keycloak, Redis server and local model. This is application-level isolation with separate databases. It does not protect against a compromised host or API. Sessions last at most 15 minutes and end on API restart. Role changes apply at the next sign-in.
