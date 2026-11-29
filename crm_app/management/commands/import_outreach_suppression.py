"""Load outreach done outside the CRM so lead research never pitches anyone twice.

Sources (any combination):
  --ledger PATH        Beat Breeze Growth outreach/ledger.csv
                       (columns time, kind, key, email, company, draft_id, note);
                       rows whose kind is sent, draft or bounced are imported.
  --domains-file PATH  one domain per line (e.g. outreach-audit/contacted-domains.txt)
  --emails-file PATH   one address per line
  --names "A,B"        company or group names to exclude (e.g. partner hotel groups)
  --names-file PATH    one name per line

Re-running is safe: rows are matched on source + domain + email + name.
--dry-run counts without writing.
"""
import csv
import re

from django.core.management.base import BaseCommand, CommandError

from crm_app.models import OutreachSuppression
from crm_app.services.lead_research_service import FREE_MAIL_DOMAINS, normalise_name

LEDGER_KINDS = {"sent", "draft", "bounced"}
_DOMAIN_RE = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$")


def _domain(value):
    value = (value or "").strip().lower()
    value = re.sub(r"^https?://", "", value).split("/")[0]
    if "@" in value:
        value = value.rsplit("@", 1)[1]
    if value.startswith("www."):
        value = value[4:]
    return value if _DOMAIN_RE.match(value) and value not in FREE_MAIL_DOMAINS else ""


def _lines(path):
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.split("#", 1)[0].strip()
            if line:
                yield line


class Command(BaseCommand):
    help = "Import outreach done outside the CRM (Gmail ledger, contacted domains, excluded groups)"

    def add_arguments(self, parser):
        parser.add_argument("--ledger")
        parser.add_argument("--domains-file")
        parser.add_argument("--emails-file")
        parser.add_argument("--names", default="")
        parser.add_argument("--names-file")
        parser.add_argument("--source", default="", help="Overrides the default source label")
        parser.add_argument("--reason", default="")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **opts):
        rows = []
        if opts["ledger"]:
            with open(opts["ledger"], encoding="utf-8", newline="") as handle:
                for rec in csv.DictReader(handle):
                    kind = (rec.get("kind") or "").strip().lower()
                    if kind not in LEDGER_KINDS:
                        continue
                    email = (rec.get("email") or "").strip().lower()
                    domain = _domain(rec.get("key")) or _domain(email)
                    if not domain and "@" not in email:
                        continue
                    rows.append({
                        "domain": domain, "email": email if "@" in email else "",
                        "company_name": (rec.get("company") or "")[:255],
                        "normalised_name": "",
                        "source": opts["source"] or "growth-ledger",
                        "reason": f"{kind} {(rec.get('time') or '')[:10]}".strip(),
                    })
        if opts["domains_file"]:
            for line in _lines(opts["domains_file"]):
                domain = _domain(line)
                if domain:
                    rows.append({"domain": domain, "email": "", "company_name": "", "normalised_name": "",
                                 "source": opts["source"] or "contacted-domains", "reason": opts["reason"]})
        if opts["emails_file"]:
            for line in _lines(opts["emails_file"]):
                if "@" in line:
                    rows.append({"domain": _domain(line), "email": line.lower(), "company_name": "",
                                 "normalised_name": "", "source": opts["source"] or "contacted-emails",
                                 "reason": opts["reason"]})
        names = [n.strip() for n in opts["names"].split(",") if n.strip()]
        if opts["names_file"]:
            names += list(_lines(opts["names_file"]))
        for name in names:
            norm = normalise_name(name)
            if norm:
                rows.append({"domain": "", "email": "", "company_name": name[:255], "normalised_name": norm[:255],
                             "source": opts["source"] or "excluded-group", "reason": opts["reason"]})
        if not rows:
            raise CommandError("Nothing to import: pass --ledger, --domains-file, --emails-file or --names")

        created = 0
        seen = set()
        for row in rows:
            key = (row["source"], row["domain"], row["email"], row["normalised_name"])
            if key in seen:
                continue
            seen.add(key)
            if opts["dry_run"]:
                created += not OutreachSuppression.objects.filter(
                    source=row["source"], domain=row["domain"], email=row["email"],
                    normalised_name=row["normalised_name"]).exists()
                continue
            _, made = OutreachSuppression.objects.get_or_create(
                source=row["source"], domain=row["domain"], email=row["email"],
                normalised_name=row["normalised_name"],
                defaults={"company_name": row["company_name"], "reason": row["reason"][:255]},
            )
            created += made
        self.stdout.write(f'{"Would add" if opts["dry_run"] else "Added"} {created} rows '
                          f'({len(seen)} unique in the input).')
