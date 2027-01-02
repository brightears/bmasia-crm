# A local copy of the CRM with invented data

For looking at every page, trying a change or taking screenshots without touching the live CRM. All companies,
people and prices in it are made up.

```bash
# backend, from the repository root (Python 3.12 environment with requirements-test.txt)
export DJANGO_SETTINGS_MODULE=bmasia_crm.demo_settings
python manage.py seed_demo_data          # creates .demo/demo.sqlite3 with about 300 companies
python manage.py runserver 127.0.0.1:8124

# frontend, in bmasia-crm-frontend/
REACT_APP_API_URL=http://127.0.0.1:8124 PORT=3124 npm start
```

There is one login per role: `demo.admin`, `demo.sales`, `demo.finance`, `demo.tech` and `demo.music`. Their password is
made up on each run and written to `.demo/logins.txt`. Set `CRM_DEMO_PASSWORD` to keep the same one.

For a training session add `--training`: ten practice clients whose term ends this month, with renewals in every state,
invoices, two open deals and a technical case. All other renewals are kept out of this month. Build or start the
frontend with `REACT_APP_PRACTICE_COPY=true` to put a red "PRACTICE COPY" frame around every page.

To start again, stop the backend, delete the `.demo/` folder and run the seed command once more.

What keeps the copy local:

- `demo_settings` refuses to load on Render, ignores `DATABASE_URL` and always uses the SQLite file in `.demo/`.
- Mail is written to `.demo/mail/` as files. Nothing is sent.
- Connections to other machines raise an error, and credentials for outside services are blanked.
- `seed_demo_data` refuses any other settings, any other database, and a database that already has companies.

SQLite lacks one PostgreSQL feature the CRM uses: sending an invoice without choosing recipients gives an error here
and works on the live system.
