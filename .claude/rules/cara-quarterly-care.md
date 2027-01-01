---
paths:
  - "crm_app/cara_*"
  - "crm_app/tests/*cara*"
  - "tests/cara_readonly/**"
---

# Cara customer-care read integration

## Scope and defaults

The separate Cara principal can read only these GET endpoints:

- `/api/v1/cara/capabilities/`
- `/api/v1/cara/customer-care/`

It is not a Django user, generic API bearer, Rene credential, or general CRM
writer; its only writes are the switched care endpoints described below.
Session authentication and unrelated tokens do not grant access. On the read
endpoints all non-GET methods and unknown/duplicate query parameters are denied. Empty or expired
credential settings disable access. Responses are private and `no-store`.

Configure `CARA_CUSTOMER_CARE_TOKEN_SHA256` and
`CARA_CUSTOMER_CARE_TOKEN_EXPIRES_AT` using the accountable deployment operator.
Only a SHA-256 digest of a separately generated, high-entropy Cara bearer is
stored by this server. The plaintext token belongs only in Cara's private
runtime, never Git, command arguments, deployment logs, or these documents.
Do not use `mint_agent_tokens --agent cara`, which creates a broader role.

The projection provides active-contract company identities, contact preference
flags, subscription dates, support metadata/counts and positive CRM renewal
activity. It includes contradictory inactive-company flags for review instead
of silently dropping active subscriptions. At most 50 accounts and 25 related
records of each kind are returned. All truncated sets are explicit. It never
reads notes, support descriptions, email bodies, attachments, remote-access
details or financial values. Relationship personalization comes from separately
authorized email history, not this metadata projection.

Complete cross-agent history and absence of formal renewal activity cannot be
inferred from CRM silence. Those fields remain UNKNOWN unless positive CRM
activity provides a hold. A CRM email log is not a Gmail delivery guarantee.

## Care-touch and care-summary writes

Two write endpoints accept the same Cara bearer (no session, JWT or DRF token),
and only while `CARA_CARE_WRITES_ENABLED` is true. It defaults to off; when off
both return 403 "Cara care writes are disabled" and the capability lists are
unchanged (`care_writes_enabled: false`). The read endpoints stay GET-only.

- `POST /api/v1/cara/touches/` records one append-only `CareTouch` (strict JSON,
  unknown keys and query parameters refused). `idempotency_key` makes retries
  safe: same key and same body returns 200 `replayed: true`; same key with a
  different body, or a (`mailbox`, `gmail_message_id`) already stored under
  another key, returns 409. Only a `check_in` with `source=send` and a contact
  moves that contact's `last_contacted`, and never backwards; the old value is
  kept on the touch (`previous_last_contacted`). `source=gmail_backfill` needs a
  `backfill_batch` and never changes contacts.
- `PUT /api/v1/cara/companies/<uuid>/care-summary/` replaces the company's care
  summary (max 2000 characters) under an optimistic lock on
  `expected_updated_at` (null for the first write); a stale value returns 409
  with the current timestamp. The website and MCP show these fields read-only.

Each write leaves one `AuditLog` row with the auth method and principal, never
the summary text or email addresses. A backfill batch is reverted with a dry
run first, then execute, in a Render one-off shell:

```bash
python manage.py shell -c "from crm_app.services.care_touches import revert_backfill_batch as r; print(r('<batch>'))"
python manage.py shell -c "from crm_app.services.care_touches import revert_backfill_batch as r; print(r('<batch>', execute=True))"
```

The projection adds `care_summary`, `care_summary_updated_at`,
`last_care_touch`, `last_care_check_in` per account and `current_by_date` per
contract row. These fields are part of `evidence_sha256`, so a new touch or
summary changes the account's evidence hash.

## Client requests as cases

`/api/v1/cara/cases/` (`crm_app/cara_cases.py`) takes the same bearer. POST turns a
client's email into a case with the topic `client_request`, or adds it to the open
case its thread already has; GET `?case=T-...` (1 to 50) gives the state of cases to
which the agent added something, never a note or other text. An agent that holds the
case works on it with the case MCP tools and passes it on with `hand_over_case` by topic.

It needs all of this, each set by the accountable operator:

- **Switches:** `CARA_CASES_ENABLED` (default off), `CARA_CARE_WRITES_ENABLED` and
  `CASE_ROUTING_ENABLED`. With any of them off both methods return 403 and the
  capability answer is as before. The case MCP tools are registered at server start.
- **Account:** `CARA_CASE_USERNAME` names the account the cases are recorded under. It
  must be active and an agent by name (`crm_app/agent_policy.py` or
  `AGENT_INBOX_AGENT_USERNAMES`); otherwise both methods return 503
  `account_not_ready`. It must be an account of its own, not the one in
  `MAIL_TO_CRM_USERNAME` (also refused). Keep the name: GET finds only cases recorded under it.
- **Rule:** in the CRM under Case routing, a rule for the topic "Client request" with the
  agent that takes the requests in and the person behind it. Without it they go to the
  person for unclear cases; without that one too, POST returns 503 `no_owner`.
- **Migration:** `case_routing` 0003 (choices only, no change to data).

An error of the case service has `code` and `detail`. The same request again returns 200
with the present state; the same key with other content 409. An email that stands only on
closed cases returns 200 with such a case and opens nothing. An email that was deleted
from capture is refused with 409 `source_redacted`.

The mail reader (`mail_to_crm`) reads the same mail. Both look for an open case of the
Gmail thread or of the same email at the same company, so whoever comes second adds to
it. While the topic of the case is a client request it takes the reader's findings on
every topic; after a handover to another topic the usual rules apply, and only the next
requests of the client-care agent still join it. If its request is already closed, what the
reader finds in that email opens a new case that points to the earlier one.
Evidence names the Message-ID, so deleting the captured message blanks the quote, the
summary and the link here as well.

## Reversible CRM quarterly handover

`CARA_QUARTERLY_OWNER` defaults to `legacy`, preserving existing behavior.
Set it to `cara` only as part of a verified customer-care takeover. This holds
the direct quarterly sender, automatic quarterly enrollment and already queued
automatic quarterly step execution. Existing rows and attempts remain intact;
formal renewal paths are not changed. Invalid settings fail closed. Expiration
of Cara's credential never automatically restores the old sender.

The capability advertises ownership only for `CRM_QUARTERLY_SENDERS_ONLY`.
It does not establish ownership of Lyra or any other agent's check-ins. The
operator must separately reconcile those lanes and pending deliveries before
activation. Rollback to `legacy` is explicit, after reconciling Cara's uncertain
or accepted sends; never operate both owners concurrently.

## Verification and rollout

Run synthetic tests as described in `tests/cara_readonly/README.md`, review the
exact diff, publish through the authorized owner Git/Render workflow, and
verify the deployed commit plus a live Cara capability. The original read
patch had no schema migration. The care-write addition ships one additive
migration, `0105_care_touch` (a new table and three nullable/defaulted company
columns), applied by the normal deploy hooks; it adds no dependency or boot
script change and mutates no existing customer record. Confirm the live
migration state reaches 0105 before switching `CARA_CARE_WRITES_ENABLED` on.
Do not equate a Git push or process-health check with a successful Cara read.
