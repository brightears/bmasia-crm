---
paths:
  - "crm_app/**/*winback*"
  - "bmasia-crm-frontend/src/**/WinBack*"
---

# Win-back agent (churned customers)

Finds customers who left, has Claude research each one and draft a personal come-back
email, sends only after a person approves it, learns why they left, and writes a 5-step
improvement plan.

## Two ways to draft (`WINBACK_DRAFTER`)

- `session` (default, Norbert 29 Nov 2026): a weekly Claude desktop Scheduled Task on
  Norbert's Mac, on his subscription, does the research, drafting, anti-slop edit, Gmail
  drafts and reply reading. The CRM never calls the Claude API. Prompt and runbook:
  `docs/winback-weekly-task.md` (Monday 10:00 Bangkok, after lead research at 08:00).
- `api` (backup, off): the CRM calls Claude itself with `ANTHROPIC_API_KEY`
  (`draft_email`, `research_customer`, `classify_feedback`, `generate_insights`). In session
  mode these raise `WinBackError` (`require_api_drafter`).

Session flow: Draft button queues (`request_draft`) → session reads `queue` and hands in
`submit-draft` → status `pending_review` → a person clicks "Approve for Gmail draft"
(`approve_for_gmail`, status `approved`) → session makes the Gmail draft
(`record-outreach` `gmail_draft`) → Norbert sends from Gmail → session sees it in Sent
(`record-outreach` `sent`: EmailLog, `sent_at`, Message-ID, contact `last_contacted`) →
session reads replies (`session-feedback`, its own classification, deduped on Message-ID).
"Send now from the CRM" (`approve`) still works in both modes.

## Pieces

| Piece | Where |
|------|-------|
| Models | `WinBackCandidate`, `ChurnInsightReport` (`crm_app/models.py`, migration `0107_winback`) |
| Logic | `crm_app/services/winback_service.py` |
| API | `crm_app/winback_views.py`: `/api/v1/winback-candidates/` (`scan`, `queue`, `draft`, `research`, `submit-draft`, `approve-for-gmail`, `approve`, `record-outreach`, `session-feedback`, `skip`, `feedback`, `outcome`, `summary`) and `/api/v1/churn-insights/` (`inputs`, `submit`, `generate`) |
| What to pitch | `crm_app/services/writing/winback_playbook.md`: differentiators (all sold as available, Mia the Music Agent first), pricing and sensor-pilot rules. Edit it to change the pitch; the queue serves it to the session |
| Anti-slop | `crm_app/services/writing/no_ai_slop/` (Norbert's no-ai-slop skill, vendored from BrightEars-Ops); `slop_lint()` flags leftovers on every draft, both modes |
| Page | `bmasia-crm-frontend/src/pages/WinBack.tsx` at `/win-back` (Sales menu, Sales and Admin roles) |
| Weekly task | `docs/winback-weekly-task.md` |
| Cron-friendly command | `python manage.py winback_scan [--product beatbreeze] [--draft] [--limit 20] [--dry-run]` (`--draft` is API mode only) |
| Replies (API mode) | `reply_detection_service._record_winback_reply` via `check_prospect_replies --winback-only` |

## Rules

- **Nothing sends without a person.** `approve_and_send` is the only sender and
  `approve_for_gmail` only hands the email to the session for a Gmail draft. Both need the
  Sales/Admin role plus `PersonSignedInToWebsite`. The session never sends; Norbert sends
  from Gmail.
- Agents: a token whose agent-policy principal may create `winbackcandidate`
  (`agent_policy.WINBACK_AGENT_COLLECTIONS`, every active principal) may only `scan`,
  `queue`, `submit-draft`, `record-outreach`, `session-feedback` and churn-insights
  `inputs` / `submit` (`WinBackSessionAccess`). Every other write needs a person on the
  website (`PersonOnWebsiteForWrites`). A `sent` record needs status `approved` first.
- Churn = latest recurring contract Expired / Cancelled / `lifecycle_type='churn'` inside
  the window (default 183 days), and no Active/Sent contract running today and no Draft
  starting in the last 60 days or later. One-offs are excluded.
- Claude sees only the facts in `build_context()`: name, website, industry, country, city,
  product, zones, tenure, last value, how it ended, ticket counts, offline alerts, and the
  history (contracts, deals with competitors/pain points/decision criteria, ticket
  subjects, subjects of emails we sent, the care summary). Never free-form notes, ticket
  descriptions or email bodies.
- Pricing (Norbert, 29 Nov 2026): Beat Breeze USD 15/zone/month or 150/year, Epidemic
  included at no charge. Group floor USD 8 for several hundred zones (USD 7 only at 1,000+;
  lower only with Norbert's confirmation), never put in an email. Free volume-sensor pilot
  only for several hundred zones of potential (Norbert hand-carries on KL/HK/SG trips);
  small customers buy it.
- API model: `WINBACK_AI_MODEL` (default `claude-opus-5-5`), structured JSON output,
  server-side refusal fallback, `anthropic>=2.14`.
- Default offer: `WINBACK_DEFAULT_OFFER` ("2 months free when they sign a new 12-month
  plan", Norbert 28 Nov 2026). The reviewer can change it per draft.
- Sender: `WINBACK_SENDER_NAME` / `WINBACK_SENDER_TITLE`; `WINBACK_GMAIL_ADDRESS` (the
  mailbox the session drafts in, recorded on the EmailLog; empty = `EMAIL_HOST_USER`);
  optional `WINBACK_REPLY_TO` for CRM sends.
