---
paths:
  - "crm_app/**/*lead_research*"
  - "crm_app/**/*outreach_brief*"
  - "crm_app/**/*research_new_venues*"
  - "bmasia-crm-frontend/src/**/ResearchLeads*"
---

# AI lead research (weekly research bot)

A weekly routine where Claude searches the web for new hotel openings, retail
launches and QSR expansions in our markets and proposes them as leads. It only
proposes: a person approves each lead in the CRM before anything is created,
and nothing is emailed by the routine.

## Pieces

| Piece | Where |
|-------|-------|
| Models | `LeadResearchRun`, `ResearchLead` (`crm_app/models.py`, migration `0106_lead_research`) |
| Research + approve/reject | `crm_app/services/lead_research_service.py` |
| Cron command | `python manage.py research_new_venues` |
| API | `/api/v1/research-leads/` (list, `approve`, `reject`, `pending_count`), `/api/v1/lead-research-runs/` |
| Review page | `/research-leads` (`ResearchLeads.tsx`), Sales menu "AI lead research" |

## How a run works

- Model `claude-opus-5-5` (override with `LEAD_RESEARCH_MODEL`) with the
  `web_search_20260209` server tool and one strict client tool, `record_lead`,
  that Claude calls once per lead. Server-side refusal fallback is on.
- The prompt carries the qualification rules (hotels 50+ rooms 3-star+, fashion
  flagships/5+ stores, QSR 10+ outlets), Beat Breeze as the default product,
  and an EXCLUDE list of recent proposals and the newest CRM companies.
- Stored leads must have a source URL. Emails are kept only when they look like
  a published business address; the prompt forbids guessed addresses.
- Dedupe: normalised venue name + city against leads from the last 180 days,
  and venues whose company already has an active opportunity are skipped.

## Not contacting anyone twice

Norbert's Beat Breeze mailouts are sent from his own Gmail by the separate
"Beat Breeze Growth" / "BMAsia Sales" projects on his Mac. Their records
(`outreach/ledger.csv`, `data/outreach-audit/contacted-domains.txt`,
`data/state/SEND-LOG.jsonl`, the partner-group exclusion lists) never reach the CRM, so:

- `OutreachSuppression` rows hold that outside outreach. Load them with
  `python manage.py import_outreach_suppression --ledger ledger.csv`
  (sent/draft/bounced rows), `--domains-file`, `--emails-file`, and
  `--names "Hilton, Accor, Minor Hotels, Centara, Ascott, Marriott, IHG" --reason "partner group"`.
  Re-running is safe; `--dry-run` only counts. Rows are visible in Django admin.
- `contact_overlap()` checks a lead's email, company domain (email domain and website
  host, free-mail ignored) and venue/brand name against those rows, then CRM contacts,
  `EmailLog` recipients and, for review/approval, company websites and emails.
- A run skips leads that hit the suppression list, an emailed address/domain or a CRM
  contact (counted in `duplicates_skipped`, listed by the command). A company website
  match alone only warns, so a new property of a client chain is still shown.
- The review page shows the warning live and a "Check Gmail Sent" link
  (`in:sent to:(domains)`) for anything sent after the last import.
- Approving a lead with an overlap records it but starts no sequence; the task says
  to check the earlier emails first.
- Gap: the import is manual. The Growth project should push new sends to the CRM
  (or the import should run on a schedule) for this to stay current.

## Email quality (Norbert, 29 Nov 2026)

Prospect emails (`ai_service.generate_prospect_email`) follow
`crm_app/services/outreach_brief.py`:
- Leads with `lead_source='AI Research'` are researched first: Opus 5.5 with up to 5
  web searches on the receiver, then only the final email is kept.
- Every prospect email leads with what only BMAsia offers (fully licensed library with
  Epidemic Sound included, brand music, AI Radio, Mia the Music Agent, sensor-driven
  soundscapes, healthcare programmes; all sold as available, the volume sensor pilot only for
  prospects with several hundred zones), chosen for the receiver. Floor price USD 8/zone/month,
  USD 7 only at 1,000+ zones, lower only with Norbert's confirmation. The list is examples, not a menu. Standard features (scheduling etc.) may
  support, never lead.
- The no-ai-slop rules (Norbert's `~/.claude/skills/no-ai-slop`) are in the brief, and a
  draft matching `SLOP_PATTERNS` gets one rewrite pass. Drafts still wait in AI Email Drafts.

## Approving a lead

`approve_lead()` creates (or reuses) the company, adds a contact only when the
lead has a published email, creates an opportunity (`stage=Contacted`,
`lead_source='AI Research'`, value = zones x 150 (Beat Breeze $150/zone/yr) or 400), a follow-up task, and
then calls `ProspectEnrollmentService.auto_enroll_new_opportunity` after commit.
Without an email the task asks staff to find the decision maker and no sequence
starts. Approve/reject need a person on the website (`WritesOnWebsite`); agents
may read, submit leads and record outreach (see below), never review.

## Running on the Claude subscription (preferred, Norbert 29 Nov 2026)

The live research runs as a weekly local Claude session on Norbert's Mac (his
subscription, no API tokens), like his Beat Breeze Growth setup. The CRM API
path above stays in the code, switched off, as a backup.

- The session researches leads, checks them against the Growth ledger, the Sales send
  log, contacted domains, the partner groups and Gmail Sent, researches each receiver,
  and drafts the first email with the no-ai-slop skill and `outreach_brief.py`.
- It posts them to `POST /api/v1/research-leads/submit/` with an agent token:
  `{"leads": [record_lead fields + email_subject + email_body_html]}`. The CRM cleans,
  dedupes and checks the do-not-contact list again, and returns saved and skipped leads
  (every skipped lead with its reason, including one rejected for a missing source URL).
  Any active agent in `agent_policy` may submit (`LEAD_PROPOSAL_COLLECTIONS`).
  The Mac sessions use the `scout` principal (propose and record outreach only), minted with
  `python manage.py mint_agent_tokens --agent scout` and kept in `~/.config/bmasia-crm/agent-token`
  (chmod 600) on the Mac, shared with the win-back task.
- A person reviews each lead with its email on `/research-leads` (Edit email, Approve,
  Reject). Approving a lead that has a drafted email starts no CRM sequence; the task
  says to send it from Gmail. Edits are plain text, so links become "text (url)".
- After approval the session makes the Gmail draft or sends it (by the Growth project's
  send rules) and calls `POST /api/v1/research-leads/<id>/record_outreach/` with
  `{"state": "gmail_draft" | "sent", "message_id": ...}`. "sent" writes an `EmailLog`, so the
  CRM's do-not-contact check sees it.
- Agents can never approve or reject.

## Switches and rollout

- `LEAD_RESEARCH_ENABLED` (default off). With it off the command exits at once;
  `--dry-run` prints leads and saves nothing, `--force` runs once without the flag.
- Needs `ANTHROPIC_API_KEY` (already used by `ai_service.py`).
- The cron is not created by code: add a Render cron (Singapore) running
  `python manage.py research_new_venues` weekly, e.g. Monday 01:00 UTC (08:00 Bangkok).
- Each run is up to 4 web searches per requested lead (60 for 15) plus tokens; `LeadResearchRun` records
  searches and token counts per run.

## Outreach after approval

Approved leads with an email are enrolled through the existing prospect
sequences, whose `ai_email` steps wait in AI Email Drafts for approval. The
prospect-sequence cron was disabled on 30 Mar 2026 (see `render.yaml`), so the
first step only runs once that cron is on again or another sender (Lyra) picks
up `lead_source='AI Research'` opportunities.
