---
name: lead-research-weekly
description: Weekly news radar for the Beat Breeze Growth desk on Norbert's Mac. Finds new venues in Growth's active countries, checks every do-not-contact source, and hands each lead to Growth's per-country strike list. Never drafts or sends.
---

# Weekly lead radar (runs on Norbert's Claude subscription)

Canonical description of the Claude desktop Scheduled Task (Monday 08:00 Bangkok), installed at
`~/.claude/scheduled-tasks/lead-research-weekly/SKILL.md`. Since 30 Nov 2026 (Norbert): the
Beat Breeze Growth session is the only sender. This task never drafts, sends or schedules an
email, and changes a CRM record only through `submit`.

## 0. Which countries
Read Growth's active countries every run: any country with a `research/<country>-*.md` report or
an `outreach/<country>-*/` folder in `~/Projects/Beat Breeze Growth`, or an "Active countries:"
line in Growth's CLAUDE.md. A new Growth country is covered the following Monday.

## 1. Find leads (aim for 8-12 kept, quality over count)

Use the qualification rules and Beat Breeze guidance in `SYSTEM_PROMPT` of
`crm_app/services/lead_research_service.py` (BMAsia CRM repo at `/Users/benorbe/BMAsia CRM`;
read with `git show`, from main if present, else the PR branch; never check out a branch):
- Hotels/resorts 50+ rooms, 3-star+, opening or reopening within 12 months or in the
  last 6 months, rebrands, major renovations.
- Fashion/lifestyle retail: market entries, flagships, chains adding 5+ stores.
- QSR, coffee and F&B chains with 10+ outlets expanding or franchising (best AI Radio fit).
- Markets: the active Growth countries from step 0.
- Every lead: two sources, at least one from the last 6 months. Name a decision maker only
  if a public source names them. Email only if published by the company; never guess one.
- Skip partner hotel groups (Hilton, Accor, Minor Hotels, Centara, Ascott, Marriott, IHG)
  and existing clients' properties (e.g. Hyatt): those go through the group relationship.

## 2. Never contact anyone twice (drop the lead on any hit, and list why)

1. `~/Projects/Beat Breeze Growth/outreach/ledger.csv` (domain, email or company). The Growth
   guard hook only runs inside the Growth folder, so call its script directly:
   `outreach_guard.py checked <domain>` and `list <domain>` before each draft (drop on a draft or
   send in the last 90 days).
2. `~/Projects/Beat Breeze Growth/lists/*.csv` and `briefs/`.
3. `~/Projects/BMAsia Sales/data/outreach-audit/contacted-domains.txt`,
   `data/state/SEND-LOG.jsonl`, `data/state/TARGET-UNIVERSE.md`.
4. Gmail (norbert@bmasiamusic.com): search Sent and Drafts by domain and by company name.
   This is required: it caught Komeda, Little Caesars and Musinsa in the test run.
5. The CRM: `GET /api/v1/research-leads/?search=<name>` and companies/opportunities, when
   a CRM token is configured.

## 3. Fit angle, not an email
For each kept lead name the one or two BMAsia differentiators that fit (see
`crm_app/services/outreach_brief.py` and Growth's `context/facts.md`) and a suggested opening
line, checked against the no-ai-slop rules. No prices.

## 4. Hand over to Growth
- Append each kept lead to `~/Projects/Beat Breeze Growth/lists/chains-<country>.csv` (columns from
  `lists/README.md`; create the file if missing; never change existing rows), notes starting
  "CRM lead radar, <date>". Growth marks it done in the `status` column.
- Register it as `checked` (never `draft`) in the Growth ledger.
- Submit the leads to `POST /api/v1/research-leads/submit/` with the scout token read at run time
  from `~/.config/bmasia-crm/agent-token` (never printed), fit note "Handed to the Growth desk".
- Write the report (countries covered, kept, dropped with reasons) to
  `/Users/benorbe/BMAsia CRM/lead-research/reports/<date>.md`.

If Gmail or a data file is unreachable, stop and write that in the report.
