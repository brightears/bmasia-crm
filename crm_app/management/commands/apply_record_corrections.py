"""Apply an approved list of record corrections, or undo one run. Dry run by default.

Contacts, company and opportunity fields, duplicate opportunities, zone links, client
tech details and won opportunities. The file format, every refusal, the journal and the
undo rules are described in crm_app/services/record_corrections.py; how a file is sealed
for the way to production in crm_app/services/record_corrections_seal.py.

    python manage.py apply_record_corrections --public-key
    python manage.py apply_record_corrections --file list.json
    python manage.py apply_record_corrections --file list.json --execute --plan <hash> \
        [--batch <new uuid>] [--actor <username>]
    python manage.py apply_record_corrections --revert <batch id>
    python manage.py apply_record_corrections --revert <batch id> --execute --plan <hash>

--execute needs the hash printed by the dry run and stops before writing when the file or
any record changed since. --batch lets the operator note the batch id before the run starts,
so a run that dies half-way, or whose log is lost, can still be undone. An undo also closes
that id: a job still running under it writes nothing more. On Render only a
sealed file is accepted: a job's start command and its output are kept there, so neither may
carry the content in clear text.
"""
import json
import os
import re
import uuid
from collections import Counter

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from crm_app.services import record_corrections as rc
from crm_app.services import record_corrections_seal as seal


class Command(BaseCommand):
    help = 'Apply an approved list of record corrections (dry run by default), or undo one run.'

    def add_arguments(self, parser):
        what = parser.add_mutually_exclusive_group(required=True)
        what.add_argument('--file', help='Corrections file, sealed or (not on Render) plain JSON.')
        what.add_argument('--revert', metavar='BATCH_ID', help='Undo the run with this batch id.')
        what.add_argument('--public-key', action='store_true', help='Print the key files are sealed to.')
        parser.add_argument('--execute', action='store_true', help='Write. Needs --plan.')
        parser.add_argument('--plan', help='The plan hash printed by the dry run.')
        parser.add_argument('--batch', help='Batch id (UUID) for this run, chosen by the operator; used once.')
        parser.add_argument('--actor', help='Username the audit entries are attributed to.')

    def handle(self, *args, **opts):
        try:
            self._handle(opts)
        except (rc.Malformed, seal.SealError) as exc:
            raise CommandError(f'{exc}') from None
        except rc.Stopped as exc:
            raise CommandError(f'STOPPED: {exc}') from None

    def _handle(self, opts):
        if opts['public_key']:
            key, key_id = seal.public_key()
            self.stdout.write(f'record-corrections public key {key} id {key_id}')
            return
        if opts['execute'] != bool(opts['plan']):
            raise CommandError('--execute and --plan <hash of the dry run> go together.')
        if opts['plan'] and not re.fullmatch(r'[0-9a-f]{64}', opts['plan']):
            raise CommandError('--plan must be the 64-character hash printed by the dry run.')
        if opts['batch'] and not (opts['file'] and opts['execute']):
            raise CommandError('--batch goes only with --file and --execute.')
        actor = None
        if opts['actor']:
            actor = get_user_model().objects.filter(username=opts['actor']).first()
            if actor is None:
                raise CommandError('unknown --actor username.')

        self.mode = 'EXECUTE' if opts['execute'] else 'DRY-RUN'
        self.batch_id = self._batch(opts['batch']) if opts['batch'] else str(uuid.uuid4())
        self.no_main_contact = None
        self.tally, self.fields = Counter(), Counter()
        if opts['revert']:
            self._revert(opts, actor)
        else:
            self._apply(opts, actor)

    @staticmethod
    def _batch(value):
        try:
            batch = str(uuid.UUID(value))
        except ValueError:
            raise CommandError('--batch wants a UUID.') from None
        if rc.batch_used(batch):
            raise CommandError('this batch id was already used.')
        return batch

    def _read(self, path):
        try:
            with open(path, 'rb') as fh:
                data = json.loads(fh.read().decode('utf-8'))
        except (OSError, ValueError) as exc:
            raise CommandError(f'cannot read the corrections file ({exc.__class__.__name__}).') from None
        if isinstance(data, dict) and data.get('format') == seal.SEALED_FORMAT:
            return seal.unseal(data)
        if os.environ.get('RENDER'):
            raise CommandError('on Render only a sealed corrections file is accepted (see --public-key).')
        return data

    def _apply(self, opts, actor):
        label, groups = rc.parse(self._read(opts['file']))
        if any(e['op'] == 'deactivate_contact' for members in groups.values() for e in members):
            self.no_main_contact = []
        entries = sum(len(members) for members in groups.values())
        self.stdout.write(f'{rc.COMMAND} [{self.mode}] batch {self.batch_id} list {label}: '
                          f'{entries} entries in {len(groups)} groups')
        if opts['execute']:
            try:
                rc.apply(label, groups, opts['plan'], self.batch_id, actor, self._report)
            finally:
                self._summary()
            return
        _, plans = rc.make_plan(groups)
        self._dry_run(plans, rc.plan_hash(label, plans), 'would_apply')

    def _revert(self, opts, actor):
        try:
            batch = str(uuid.UUID(opts['revert']))
        except ValueError:
            raise CommandError('--revert wants a batch id.') from None
        label, groups = rc.load_batch(batch)
        self.stdout.write(f'{rc.COMMAND} revert [{self.mode}] batch {self.batch_id} of batch {batch} '
                          f'list {label or "[unknown]"}: {len(groups)} groups')
        if not groups:
            self.stdout.write('  nothing was written under this batch id')
        if opts['execute']:
            try:
                rc.revert(batch, opts['plan'], self.batch_id, actor, self._report)
                self.stdout.write('  batch id closed: a job that uses it can write nothing more')
            finally:
                self._summary()
            return
        plans = rc.make_revert_plan(groups)
        self._dry_run(plans, rc.plan_hash(f'revert:{batch}', plans), 'would_revert')

    def _dry_run(self, plans, plan_hash, word):
        for plan in plans:
            self._report(plan, word if plan.outcome == 'apply' else plan.outcome)
        self._summary()
        self.stdout.write(f'plan {plan_hash}')

    def _report(self, plan, outcome):
        written = plan.outcome == 'apply'
        settled = written or outcome in ('already_applied', 'already_reverted')
        label = outcome.upper().replace('_', '-') if settled else f'SKIPPED:{outcome}'
        self.tally[outcome if settled else f'skipped:{outcome}'] += 1
        hint = '' if settled else rc.explain(outcome)
        self.stdout.write(f'  [{label}] {plan.group}' + (f' ({hint})' if hint else ''))
        for change in plan.changes if written else []:
            self.stdout.write(f'      {rc.describe(change)}')
            for name in change.values:
                self.fields[f'{change.model}.{name}'] += 1
        if self.no_main_contact is not None:
            self.no_main_contact += plan.no_main_contact
        for note in plan.notes if written else []:
            self.stdout.write(f'      note: {note}')

    def _summary(self):
        self.stdout.write(f'\nsummary [{self.mode}] batch {self.batch_id}')
        self.stdout.write('  groups: ' + (' '.join(f'{k}={v}' for k, v in sorted(self.tally.items())) or 'none'))
        self.stdout.write('  values: ' + (' '.join(f'{k}={v}' for k, v in sorted(self.fields.items())) or 'none'))
        if self.no_main_contact is not None:
            ids = ', '.join(self.no_main_contact)
            self.stdout.write(f'  without an active main contact: {len(self.no_main_contact)}'
                              + (f' ({ids})' if ids else ''))
