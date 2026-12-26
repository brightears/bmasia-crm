---
paths:
  - "crm_app/**/*music_assistant*"
---

# Read access for the music designers' assistants (Leia, Aria)

Leia (Scott's assistant) and Aria (Kuk's assistant) may look up customers, contacts
and zones in the CRM. They may not change anything. Code: `crm_app/music_assistant_api.py`.

## What a key opens

GET only, everything else is refused:

- `/api/v1/music-assistant/` says whose key it is, until when, and what it can read
- `/api/v1/music-assistant/companies/`
- `/api/v1/music-assistant/contacts/`
- `/api/v1/music-assistant/zones/`

A key is not a CRM user. It does not work on any other API page, on `/mcp/` or on the
website, and CRM logins do not work on these four pages.

The answers hold the fields listed in `COLLECTIONS` and nothing else. Prices, contracts,
invoices, tax details and notes are left out. One thing shows through: a zone's status
says when its contract was cancelled or has expired. A new field goes to both assistants, so it
is an access change that Norbert approves; a test holds the exact list.

Parameters: `search` (every word has to match), `id`, `company_id`, `soundtrack_account_id`,
`soundtrack_zone_id`, `limit` (at most 100) and `after` (the `next_after` of the page before).
Unknown parameters are refused.

## Keys

Each assistant has its own pair of settings, `..._LEIA_...` and `..._ARIA_...`:

- `MUSIC_ASSISTANT_LEIA_TOKEN_SHA256`: the SHA-256 digest of the key, never the key itself
- `MUSIC_ASSISTANT_LEIA_TOKEN_EXPIRES_AT`: a time with a zone (`2027-12-31T00:00:00+07:00`), or `never`

Both are blank by default, and then that assistant has no access. Make the key on the
assistant's own server, where it stays; only the digest goes into Render. The same digest
for both assistants opens for neither, also when one of the two has expired.

To switch a key off, clear its digest. To replace it, set the digest of the new one.

Do not use `mint_agent_tokens --agent leia` or `--agent aria`: that creates an Admin user.

Every read leaves a `crm_auth` line in the server log with `method=music_assistant_bearer`
and the assistant's name, never the key or the search words.

## Rollout

No migration and no new dependency. After the deploy and before any key is set, all four
pages answer 401. Set one assistant's two settings, then check `/api/v1/music-assistant/`
with the key from its server.
