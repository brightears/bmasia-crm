---
name: lead-research-weekly
description: Weekly Beat Breeze lead research on Norbert's Mac. Finds new venues, checks every do-not-contact source and Gmail, researches each receiver and saves first-email drafts in Gmail. Never sends.
---

# Weekly lead research (runs on Norbert's Claude subscription)

Canonical copy of the Claude desktop Scheduled Task prompt (Monday 08:00 Bangkok).
Install it as `~/.claude/scheduled-tasks/lead-research-weekly/SKILL.md`. Rules from
Norbert, 28-29 Nov 2026. This task drafts only: it never sends an email, never
approves anything and never changes a CRM record except through `submit`.

## 1. Find leads (aim for 8-12 kept, quality over count)

Use the qualification rules and Beat Breeze guidance in `SYSTEM_PROMPT` of
`crm_app/services/lead_research_service.py` (BMAsia CRM repo at `/Users/benorbe/BMAsia CRM`;
read with `git show`, from main if present, else the PR branch; never check out a branch):
- Hotels/resorts 50+ rooms, 3-star+, opening or reopening within 12 months or in the
  last 6 months, rebrands, major renovations.
- Fashion/lifestyle retail: market entries, flagships, chains adding 5+ stores.
- QSR, coffee and F&B chains with 10+ outlets expanding or franchising (best AI Radio fit).
- Markets: Thailand, Vietnam, Malaysia, Singapore, Indonesia, Cambodia.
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

## 3. Research the receiver, then draft the first email

Follow `~/.claude/skills/no-ai-slop/SKILL.md` and `references/bmasia.md`, and
`crm_app/services/outreach_brief.py` (what to lead with, pricing, the slop rules):
- Lead with the one or two differentiators that fit this venue: fully licensed library with
  Epidemic Sound included at no extra charge, brand music, AI Radio, Mia the Music Agent,
  sensor-driven live soundscapes, healthcare programmes. All are sold as available.
- The volume sensor pilot only for prospects with potential for several hundred zones.
- No prices in a cold email. Floor USD 8/zone/month (USD 7 only at 1,000+ zones; lower only
  with Norbert's confirmation).
- Recipient's language and register where it isn't English (Thai for Thai SMEs).
- Short closing with "Norbert". No signature block: Gmail adds his own.
- No links in email bodies (Growth desk rule, 6 Nov 2026).

## 4. Save, never send

- Create one Gmail draft per lead that has a published email, in norbert@bmasiamusic.com
  (HTML, `include_signature: true`). Never call send.
- Record each draft in `~/Projects/Beat Breeze Growth/outreach/ledger.csv` the way the Growth
  desk's outreach guard expects (kind `draft`, via `outreach_guard.py register-draft <id> <email>`),
  so the Growth desk never pitches it again.
- When a CRM agent token is configured (`scout`, read at run time from
  `~/.config/bmasia-crm/agent-token`; never print it), also `POST /api/v1/research-leads/submit/` with the
  leads plus `email_subject` / `email_body_html`, so they appear on the CRM review page.
- Write a short report (kept leads with score and verdict, dropped leads with the reason,
  drafts created) to `/Users/benorbe/BMAsia CRM/lead-research/reports/<date>.md`.

If the Mac was asleep at 08:00, run at the next opportunity the same day. If Gmail or a
data file is unreachable, stop and write that in the report instead of drafting.
