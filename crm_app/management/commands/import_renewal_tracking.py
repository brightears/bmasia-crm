"""Bring follow-up dates, music-off dates and remarks from the renewal sheets into the CRM, once.

    python manage.py import_renewal_tracking --file list.json
    python manage.py import_renewal_tracking --file list.json --execute --plan <hash>
    python manage.py import_renewal_tracking --revert <batch id> [--execute --plan <hash>]

Dry run unless --execute; that needs the hash the dry run printed and stops before writing when
the file or any row concerned changed since. File:

    {"format": "renewal-tracking/v1", "entries": [{"contract_id": ..., "values": {<field>: ...}}]}

with the fields of ``services/renewal_tracking.py``. Only empty fields are filled: an entry that
differs from something already noted is skipped as a whole and named. Everything is written in one
transaction, with one audit row per term that carries the batch id; --revert puts each earlier value
back unless somebody changed that field since. A remark that looks like it holds money, an email
address or a phone number stops the file. Remarks are never printed. On Render only a file sealed with
``record_corrections_seal`` is accepted (public key: apply_record_corrections --public-key).
"""
import json
import os
import re
import uuid
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from agent_inbox.validation import ServiceError
from crm_app.dates import business_today
from crm_app.models import AuditLog, Contract, RenewalTracking
from crm_app.services import record_corrections_seal as seal
from crm_app.services.renewal_tracking import (
    CONTACT_DATES, FIELDS, FOLLOWUPS, check_order, clean, version_of, waits_to_start,
)

FORMAT = 'renewal-tracking/v1'
COMMAND = 'import_renewal_tracking'
# The same patterns as seed/build-seed.py of the Theo package, which lists these remarks for a person.
_DATES = re.compile(r'\b(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{1,2}-\d{1,2})\b')
_NUMBERS_OF_RECORDS = re.compile(r'\b[A-Z]{2,}[-A-Z]*\d+\b')
_PRIVATE = re.compile(
    r'\S@\S'  # an email address
    r'|[$\u20ac\u00a3\u0e3f\u00a5]|\b(?:USD|THB|EUR|HKD|SGD|GBP|AUD|JPY|CNY|IDR|MYR|VND|PHP|AED|INR|baht|dollars?|price|discount|fee)\b'
    r'|\d[\d,]*[.,]\d{2}\b|\d{1,3}(?:,\d{3})+|\b\d{3,}\s*(?:/|per\b)|\b\d+\s*(?:%|k\b)'  # amounts
    r'|(?:\+|\b00)\d[\d\s().-]{6,}\d|\b\d(?:[\s().-]?\d){7,}\b',  # phone numbers
    re.IGNORECASE)


def looks_private(remark):
    """Money, an email address or a phone number. Dates and contract numbers are neither."""
    return bool(_PRIVATE.search(_NUMBERS_OF_RECORDS.sub(' ', _DATES.sub(' ', remark))))


def _plain(value):
    return value.isoformat() if hasattr(value, 'isoformat') else value


class Command(BaseCommand):
    help = 'Import renewal follow-up dates and remarks (dry run by default), or undo one import.'

    def add_arguments(self, parser):
        what = parser.add_mutually_exclusive_group(required=True)
        what.add_argument('--file')
        what.add_argument('--revert', metavar='BATCH_ID')
        parser.add_argument('--execute', action='store_true')
        parser.add_argument('--plan', help='The hash printed by the dry run.')

    def handle(self, *args, **opts):
        if opts['execute'] != bool(opts['plan']):
            raise CommandError('--execute and --plan <hash of the dry run> go together.')
        try:
            wanted = self._reverted(opts['revert']) if opts['revert'] else self._entries(opts['file'])
            with transaction.atomic():
                plans = self._plan(wanted, revert=bool(opts['revert']))
                plan_hash = seal.keyed_hash([opts['revert'] or '', plans])
                if opts['execute'] and opts['plan'] != plan_hash:
                    raise CommandError('STOPPED: the file or a record changed since the dry run. Nothing was written.')
                batch = str(uuid.uuid4())
                if opts['execute']:
                    self._write(plans, batch, opts['revert'])
        except seal.SealError as exc:
            raise CommandError(str(exc)) from None
        for plan in plans:
            shown = ', '.join(f'{name}' + ('' if name == 'remark' else f' {new or "empty"}')
                              for name, (_, new) in plan['changes'].items())
            kept = f" (changed since, stays: {', '.join(plan['kept'])})" if plan['kept'] else ''
            self.stdout.write(f"  [{plan['outcome']}] {plan['number'] or plan['contract_id']} {shown}".rstrip() + kept)
        self.stdout.write('summary: ' + ' '.join(f'{k}={v}' for k, v in sorted(Counter(
            p['outcome'] for p in plans).items())))
        self.stdout.write(f'written, batch {batch}' if opts['execute'] else f'dry run, nothing written. plan {plan_hash}')

    @staticmethod
    def _entries(path):
        try:
            with open(path, encoding='utf-8') as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise CommandError(f'cannot read the file ({exc.__class__.__name__}).') from None
        if isinstance(data, dict) and data.get('format') == seal.SEALED_FORMAT:
            data = seal.unseal(data)
        elif os.environ.get('RENDER'):
            raise CommandError('on Render only a sealed file is accepted.')
        if not isinstance(data, dict) or data.get('format') != FORMAT or not isinstance(data.get('entries'), list):
            raise CommandError(f'the file must have format {FORMAT} and a list of entries.')
        wanted, today = {}, business_today()
        for index, entry in enumerate(data['entries']):
            try:
                key = str(uuid.UUID(entry['contract_id']))
                values = entry['values']
                if set(entry) != {'contract_id', 'values'} or not values or set(values) - set(FIELDS) or key in wanted:
                    raise ValueError
                values = clean(values, today)
                if any(value in (None, '') for value in values.values()):
                    raise ValueError
            except ServiceError as exc:
                raise CommandError(f'entry {index}: {exc.detail}') from None
            except (KeyError, TypeError, ValueError, AttributeError):
                raise CommandError(f'entry {index}: wrong keys, empty value, or a term that is listed twice.') from None
            if looks_private(values.get('remark', '')):
                raise CommandError(f'entry {index}: the remark looks like it holds money, an email address or a phone '
                                   'number. Take it out of the file.')
            wanted[key] = {name: (None, value) for name, value in values.items()}
        return wanted

    @staticmethod
    def _reverted(batch):
        rows = AuditLog.objects.filter(model_name='RenewalTracking', additional_data__batch=batch)
        wanted = {}
        for row in rows:
            old = clean({name: pair['old'] or '' for name, pair in row.changes.items()}, business_today())
            new = clean({name: pair['new'] or '' for name, pair in row.changes.items()}, business_today())
            wanted[row.record_id] = {name: (new[name], old[name]) for name in new}
        if not wanted:
            raise CommandError('nothing was written under this batch id.')
        return wanted

    @staticmethod
    def _plan(wanted, *, revert):
        contracts = {str(c.pk): c for c in Contract.objects.select_for_update().order_by('pk')
                     .only('pk', 'status', 'contract_number', 'start_date', 'renewed_from_id').filter(pk__in=wanted)}
        stored = {str(t.pk): t for t in RenewalTracking.objects.filter(pk__in=wanted)}
        plans = []
        for key, values in sorted(wanted.items()):
            contract, tracking = contracts.get(key), stored.get(key)
            before = {name: getattr(tracking, name, '' if name == 'remark' else None) for name in FIELDS}
            changes = {name: new for name, (_, new) in values.items() if before[name] != new}
            kept = []
            if revert:  # field by field: what somebody changed since stays
                kept = [name for name in changes if before[name] != values[name][0]]
                changes = {name: new for name, new in changes.items() if name not in kept}
                try:
                    check_order({**before, **changes})
                except ServiceError:  # a person went on from an imported follow-up: those dates stay together
                    kept += [name for name in changes if name in FOLLOWUPS]
                    changes = {name: new for name, new in changes.items() if name not in kept}
            outcome = 'WRITE' if changes else 'SKIPPED:changed since' if kept else 'ALREADY'
            if contract is None:
                outcome = 'SKIPPED:no such contract'
            elif revert:
                pass
            elif contract.status == 'Draft':
                outcome = 'SKIPPED:draft'
            elif waits_to_start(contract, business_today()) and set(changes) & set(CONTACT_DATES):
                outcome = 'SKIPPED:renewal that has not started'
            elif any(before[name] not in ('', None) for name in changes):
                outcome = 'SKIPPED:something else is noted'
            elif set(changes) & set(FOLLOWUPS):
                try:
                    check_order({**before, **changes})
                except ServiceError as exc:
                    outcome = f'SKIPPED:{exc.code}'
            plans.append({
                'contract_id': key, 'number': contract.contract_number if contract else '', 'outcome': outcome,
                'version': version_of(tracking), 'kept': kept,
                'changes': {n: (_plain(before[n]), _plain(new)) for n, new in changes.items()} if outcome == 'WRITE' else {},
            })
        return plans

    @staticmethod
    def _write(plans, batch, reverts):
        today = business_today()
        for plan in plans:
            if plan['outcome'] != 'WRITE':
                continue
            tracking = RenewalTracking.objects.filter(pk=plan['contract_id']).first()
            created = tracking is None
            tracking = tracking or RenewalTracking(contract_id=plan['contract_id'])
            for name, value in clean({n: new or '' for n, (_, new) in plan['changes'].items()}, today).items():
                setattr(tracking, name, value)
            tracking.updated_by_username = COMMAND
            tracking.save()
            AuditLog.objects.create(
                user=None, action='CREATE' if created else 'UPDATE', model_name='RenewalTracking',
                record_id=plan['contract_id'], user_agent=f'manage.py {COMMAND}',
                changes={name: {'old': old, 'new': new} for name, (old, new) in plan['changes'].items()},
                additional_data={'batch': batch, 'reverts': reverts or ''},
            )
