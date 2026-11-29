# Win-back agent (churned customers)

Finds customers who left, has Claude draft a personal come-back email, sends only
after a person approves it, learns why they left, and writes a 5-step improvement plan.

## Pieces

| Piece | Where |
|------|-------|
| Models | `WinBackCandidate`, `ChurnInsightReport` (`crm_app/models.py`, migration `0106_winback`) |
| Logic | `crm_app/services/winback_service.py` |
| API | `crm_app/winback_views.py`: `/api/v1/winback-candidates/` (`scan`, `research`, `draft`, `approve`, `skip`, `feedback`, `outcome`, `summary`) and `/api/v1/churn-insights/` (`generate`) |
| What to pitch | `crm_app/services/writing/winback_playbook.md`: differentiators with status (Available / Pilot / Coming), pricing and sensor-pilot rules. Edit it to change the pitch |
| Anti-slop | `crm_app/services/writing/no_ai_slop/` (Norbert's no-ai-slop skill, vendored from BrightEars-Ops) |
| Page | `bmasia-crm-frontend/src/pages/WinBack.tsx` at `/win-back` (Sales menu, Sales and Admin roles) |
| Cron-friendly command | `python manage.py winback_scan [--product beatbreeze] [--draft] [--limit 20] [--dry-run]` |
| Replies | `reply_detection_service._record_winback_reply`; run `python manage.py check_prospect_replies --winback-only` on a schedule (the prospect cron is off since 30 Mar 2026, so nothing reads replies until a cron runs this) |

## Rules

- **Nothing sends without a person.** `approve_and_send` is the only sender, and the
  `approve` action needs the Sales/Admin role plus `PersonSignedInToWebsite` (no API
  tokens, no agent accounts). Drafting, scanning and the command never send.
- Churn = latest recurring contract Expired / Cancelled / `lifecycle_type='churn'` inside
  the window (default 183 days), and no Active/Sent contract running today and no Draft
  starting in the last 60 days or later (a renewal already in progress). One-offs are
  excluded. Expired contracts that were really renewed show as `Renewed`, not here.
- Every draft is three Claude calls: `research_customer()` (web search, `web_search_20260209`,
  plus CRM history; reused for 30 days), the draft (writes to the customer's likely pain
  points with the playbook's differentiators; standard features like scheduling only as
  support), then `polish_email()` with the no-ai-slop skill and its eval. `slop_lint()`
  catches leftovers; if any, one more edit, and what is still left shows on the review
  dialog as `quality_flags`. A failed research call does not block the draft.
- Claude sees only the facts in `build_context()`: name, website, industry, country, city,
  product, zones, tenure, last value, how it ended, ticket counts, offline alerts, and the
  history (contracts, deals with competitors/pain points/decision criteria, ticket
  subjects, subjects of emails we sent, the care summary). Never free-form notes, ticket
  descriptions or email bodies.
- Pricing facts (Norbert, 29 Nov 2026): Beat Breeze USD 15/zone/month or 150/year,
  Epidemic included at no charge; the USD 8 floor for several hundred zones is never put
  in an email. Free volume-sensor pilot only for several hundred zones of potential
  (Norbert hand-carries on KL/HK/SG trips); small customers buy it.
- Model: `WINBACK_AI_MODEL` (default `claude-opus-5-5`) with structured JSON output and
  server-side refusal fallback. Needs `ANTHROPIC_API_KEY` and `anthropic>=2.14`.
- Default offer: `WINBACK_DEFAULT_OFFER` ("2 months free when they sign a new 12-month
  plan", chosen by Norbert 28 Nov 2026). The reviewer can change it per draft.
- Sender line: `WINBACK_SENDER_NAME` / `WINBACK_SENDER_TITLE`; optional `WINBACK_REPLY_TO`.
  Replies are only auto-captured when they land in the mailbox `check_prospect_replies`
  reads (`PROSPECT_REPLY_EMAIL`).
