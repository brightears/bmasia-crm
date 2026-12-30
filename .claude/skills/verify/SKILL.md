---
name: verify
description: Check a CRM change by really using it, with tests, in a local copy with invented data, on the pull request and on the live CRM. Use after changing backend, frontend, PDF or email code and before saying that something works.
---

# Verify a CRM change

Finance and staff work in the live CRM every day, so try a change in the local copy first. Say in your
report which of these steps you did. "Tests pass" is not "it works in the CRM".

## 1. Tests for what you changed

Set up a fresh worktree once (Python 3.12):

```bash
uv venv --python 3.12.8 .venv
uv pip install --python .venv/bin/python -r requirements.txt -r requirements-test.txt
```

On a Mac every command stops with `Can't open file "DejaVuSans.ttf"` until the PDF font is there. This
takes it from the matplotlib package and puts it only in this worktree's `.venv`:

```bash
uv pip install --python .venv/bin/python --no-deps --target .venv/dejavu matplotlib
cp .venv/dejavu/matplotlib/mpl-data/fonts/ttf/DejaVuSans{,-Bold}.ttf .venv/lib/python3.12/site-packages/reportlab/fonts/
```

Then run the tests of your area, not the whole suite:

```bash
.venv/bin/python -m pytest -q -p no:cacheprovider crm_app/tests/test_<area>.py
cd bmasia-crm-frontend && npm ci && npm run typecheck && npm test -- --watchAll=false <name>
```

Without `DATABASE_URL` the tests use SQLite. For locking, date or JSON queries, create your own empty
local Postgres database and set `DATABASE_URL` to it. Never set it to the live database.

A change to money, dates or documents needs a test that fails without it.

## 2. Use it in the local copy

`docs/local-demo.md` starts a CRM with 300 invented companies. It can't send mail or reach other
systems. Sign in with the role that will use the change, because pages differ per role, and do what a
colleague would do: open the page, fill in the form, save, reload, and check that it is still there.

Always start the frontend with `REACT_APP_API_URL` as that page says. Without it the pages use the
**live** CRM (the fallback in `src/services/authService.ts`), so a plain `npm start` works on real
customer data.

For quote and invoice PDFs, make samples and look at every page as a picture:

```bash
.venv/bin/python scripts/preview_commercial_pdf_v2.py <folder>
pdftoppm -r 80 -png <folder>/invoice-preview-v2.pdf <folder>/invoice
```

Check totals, currency, dates, page breaks and the BMAsia company. The Thai and Hong Kong companies have
different details.

## 3. On the pull request

`gh pr checks <number>`: all backend tests on Postgres, and the frontend type check, tests and build.
"Check for missing migrations" may show a warning without failing; read it if you changed a model.

## 4. On the live CRM, after Norbert merges

1. Wait until the deploys of both services are live in Render (ids in `.claude/rules/deployment.md`).
   `https://bmasia-crm.onrender.com/healthz/` says that the backend is up and, in `commit`, which commit it runs.
2. Open the changed page on https://bmasia-crm-frontend.onrender.com. If it needs a sign-in, ask Norbert
   to sign in. Never use a login written down in this repository.
3. Only look. Don't create, change, send or delete a real record as a test unless Norbert said so.

If you can't sign in, give Norbert the page, what to click and what he should see.

## Report

What you did, what you saw, and what nobody has checked yet. Add a screenshot for a visible change.
