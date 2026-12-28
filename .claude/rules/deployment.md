# Deployment Rules for BMAsia CRM

## How a change goes live

1. Work on a branch in its own worktree and open a pull request against `main`.
2. The checks run by themselves: backend tests, then frontend type check, tests and build.
3. Norbert approves each merge. **Merging to `main` deploys both services**, so never push to `main`
   and never merge without his yes for that pull request.
4. After the deploy, check the changed page or endpoint on the production URL.

How to check a change before and after the merge: the `verify` skill
(`.claude/skills/verify/SKILL.md`). This repository is public: no passwords, keys or customer data in files,
commits or pull requests.

### Production Infrastructure
| Service | URL/ID |
|---------|--------|
| Platform | Render.com |
| Backend URL | https://bmasia-crm.onrender.com |
| Frontend URL | https://bmasia-crm-frontend.onrender.com |
| Admin Panel | https://bmasia-crm.onrender.com/admin/ |
| Database | PostgreSQL (dpg-d3cbikd6ubrc73el0ke0-a) |

### Render Service IDs
- Backend (Django): `srv-d13ukt8gjchc73fjat0g`
- Frontend (React): `srv-d3clctt6ubrc73etb580`
- Email Automation Cron: `crn-d4b9g875r7bs7391al2g` (daily 03:00 UTC / 10 AM Bangkok)
- Email Sequences Cron: `crn-d66mhcbnv86c73d6e4kg` (every 20 min)
- Soundtrack Sync Cron: `crn-d5ea7j2li9vc73dccnb0` (hourly)
- Task Digest Cron: `crn-d65drn75r7bs73cpu72g` (daily 02:00 UTC / 9 AM Bangkok)
- Prospect Sequences Cron: `crn-d6ghca94tr6s73b8ievg` (every 20 min)

### Python Version
- Pinned to **3.12.8** via `.python-version` + `runtime.txt`
- CRITICAL: Do NOT upgrade to 3.13+ — psycopg2-binary 2.9.9 ABI incompatible with 3.13
- Render crons use `.python-version` to determine Python version

### Deploying by hand
Only when an automatic deploy failed or an environment variable changed, and only on Norbert's yes: the
`/deploy-backend` and `/deploy-frontend` commands. `RENDER_API_KEY` comes from the environment.
