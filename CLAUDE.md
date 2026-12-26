# Claude Code Instructions for BMAsia CRM

## Rules that always apply

1. Work on a branch and open a pull request. Norbert approves every merge, and merging to `main` deploys.
   See `.claude/rules/deployment.md`.
2. Finance and staff use this system every day. A change to money, dates or documents needs a test that
   fails without it.
3. This repository is public: no passwords, keys or customer data in files, commits or pull requests.
4. The topic files in `.claude/rules/` load when you open a matching file. For a question or a plan, read
   the matching one first (table below).

## Quick Reference

| Documentation | Location |
|--------------|----------|
| Deployment workflow | `.claude/rules/deployment.md` |
| Sub-agent usage | `.claude/rules/subagents.md` |
| Finance module | `.claude/rules/finance-module.md` |
| Implementation history | `.claude/rules/implementation-history.md` |
| Finance plan | `.claude/plans/memoized-churning-bird.md` |
| Win-back agent | `.claude/rules/winback-agent.md` |
| Lead research | `.claude/rules/lead-research.md` |
| Cara, customer care access | `.claude/rules/cara-quarterly-care.md` |
| Music designers' assistants | `.claude/rules/music-assistant-read.md` |
| Numbered renewal PDFs | `.claude/rules/renewal-review-numbering.md` |

## Production URLs

- **Backend**: https://bmasia-crm.onrender.com
- **Frontend**: https://bmasia-crm-frontend.onrender.com
- **Admin**: https://bmasia-crm.onrender.com/admin/

## Project Overview

BMAsia CRM is a comprehensive Customer Relationship Management system:
- **Backend**: Django + Django REST Framework
- **Frontend**: React + TypeScript + Material-UI
- **Database**: PostgreSQL on Render
- **Integrations**: Soundtrack Your Brand API, Gmail SMTP

## Key Features

- ✅ Company/Contact/Contract/Quote/Invoice management
- ✅ Soundtrack API integration for zone management
- ✅ Email automation with sequences and triggers
- ✅ Professional PDF generation (Quotes, Invoices, Contracts)
- ✅ Finance module (Revenue, AR, AP, P&L, Cash Flow, Balance Sheet) - ALL 6 PHASES COMPLETE

## Slash Commands

| Command | Purpose |
|---------|---------|
| `/deploy-backend` | Deploy Django by hand (needs Norbert's yes) |
| `/deploy-frontend` | Deploy React by hand (needs Norbert's yes) |
| `/deploy-all` | Deploy both by hand (needs Norbert's yes) |
| `/test-api` | Test API endpoints |
| `/commit-push` | Commit, push the branch, open a pull request |
| `/save-checkpoint` | Create session checkpoint |

## Finance and contract templates

### Finance & Accounting Module
| Phase | Status | Route |
|-------|--------|-------|
| 1. Revenue Dashboard | ✅ | `/revenue` |
| 2. AR Aging | ✅ | `/finance/ar` |
| 3. Expense + AP Aging | ✅ | `/finance/ap` |
| 4. Profit & Loss | ✅ | `/finance/pl` |
| 5. Cash Flow | ✅ | `/finance/cash-flow` |
| 6. Balance Sheet | ✅ | `/finance/balance-sheet` |

### Contract Templates (Jan 15, 2026)
- **Management Page**: `/contract-templates` - Full CRUD for contract templates
- **ContractForm Dropdown**: Select template when creating/editing contracts
- **Files**: `ContractTemplates.tsx`, `ContractTemplateForm.tsx`
- **Navigation**: Administration → Contract Templates
- **Variables**: `{{company_name}}`, `{{contract_number}}`, `{{start_date}}`, `{{end_date}}`, `{{value}}`, `{{currency}}`

## Key Project Files

### Backend (Django)
- Models: `crm_app/models.py`
- Views: `crm_app/views.py`
- Services: `crm_app/services/`
- Admin: `crm_app/admin.py`

### Frontend (React)
- Pages: `bmasia-crm-frontend/src/pages/`
- Components: `bmasia-crm-frontend/src/components/`
- API: `bmasia-crm-frontend/src/services/api.ts`
- Types: `bmasia-crm-frontend/src/types/index.ts`

## Environment Variables

Key variables in `.env`:
- `DATABASE_URL` - PostgreSQL connection
- `EMAIL_HOST_USER/PASSWORD` - Gmail SMTP
- `RENDER_API_KEY` - Render deployment API
- `SOUNDTRACK_API_TOKEN` - Soundtrack API

## Multi-Entity Support

| Entity | Currency | For |
|--------|----------|-----|
| BMAsia (Thailand) Co., Ltd. | THB | Thailand/HK clients |
| BMAsia Limited | USD | International clients |

---

**For detailed documentation, see the `.claude/rules/` directory.**
