"""Record corrections: contacts, companies, opportunities, zone links, client tech details.

Used by the ``apply_record_corrections`` command. Contracts themselves are corrected
with ``apply_contract_corrections`` (format v2); nothing here changes a contract row.

FILE (JSON; unknown keys are rejected, a malformed file stops before any database read)
    {"format": "record-corrections/v1", "list": "<label>", "entries": [<entry>, ...]}
  Every entry has ``op``, ``group`` and ``evidence`` (one line), plus:

  set_fields          model (company | opportunity | tech_detail), record_id and
                      changes: [{"field", "expected", "new"}]. Values are strings
                      (or true/false, whole numbers, null). null and "" both mean blank.
                      Only the fields in FIELDS may be named. Optionally requires:
                      {field: value} the record must hold already, for a list that may
                      only follow another one (a renewal gets its deal_kind before it
                      is moved to Won, or it counts as a new sale). An opportunity that
                      moves to Won or Lost must end up with an actual_close_date, and
                      contracted_product or contracted_zone_count need the date they were
                      checked (contracted_synced_at) among the changes. A change of stage or
                      lost_reason must leave a state that Opportunity.duplicate_problem and
                      save() allow: the reason duplicate only with a kept deal (that is
                      mark_duplicate), no lost_reason on a deal that is not Lost, and a deal
                      that is marked as a duplicate stays Lost with that reason.
  create_contact      company_id, contact {name, email, contact_type[, title][, is_primary]
                      [, any of EMAIL_SETTINGS: true or false; model default when absent]}
                      and optionally replaces_primary_id: the contact that is the
                      company's main contact now and hands that role to the new one.
  deactivate_contact  contact_id, expected_email, note (appended to the contact's
                      notes) and optionally needs_other_contact: true, which refuses
                      to leave the company without an active contact. A main contact also
                      loses that flag; successor_email names the active contact of the
                      company that gets it. Companies left without an active main contact
                      are counted in the output.
  mark_duplicate      opportunity_id, kept_id, expected {"stage", "lost_reason"},
                      actual_close_date and quote_ids (every quote of the duplicate, as
                      read). Moves those quotes to the kept opportunity, then sets stage
                      Lost, lost_reason duplicate, duplicate_of and, when the deal has no
                      close date yet, actual_close_date.
  link_zone           contract_id, zone_id, expected {"status", "start_date",
                      "end_date"}. Links a zone to an Active contract that has no zone
                      links yet; the link starts on the contract's start date. Optionally
                      moves_from {contract_id, status, end_date}: the ended term that still
                      holds the zone; its link is closed on that term's end date.
  create_opportunity  company_id and opportunity {name, stage "Won", plus any of the
                      opportunity fields in FIELDS}.

SAFETY MODEL
  * Nothing is ever deleted.
  * plan() reads only. apply() needs the hash of a plan, makes the plan again and
    stops before the first write when the two differ. The plan covers the file, every
    old and new value, every refusal and the updated_at of every record it would
    change, so any edit since the dry run stops the run.
  * Entries sharing a ``group`` are applied together or not at all, in one
    transaction, with the rows locked. The group's plan is made once more under the
    locks; a difference stops the whole run (groups already done stay done).
  * A record whose current value is neither the expected nor the new one is refused
    with a named reason and never overwritten. A value that is already right is left.
  * A record may appear in one group of a file only.
  * A field this version of the CRM does not have refuses its group
    (field_not_available), as does a choice it does not know (value_not_available).

SIDE EFFECTS: NONE
  Existing rows are written with queryset.update(): no save() and no signal, so a
  company write never starts the Soundtrack sync that hangs on Company's post_save.
  save() sets stage_changed_at when an opportunity's stage changes; that is done here
  as well. New contacts, opportunities and zone links use save(): those models have no
  signal receivers, and Contact.save() would only take the main-contact flag from
  another contact, which is refused unless the file names that contact.

AUDIT AND JOURNAL
  Each changed or created row gets one AuditLog row, written in the group's
  transaction. It is also the undo journal: additional_data["journal"] holds the
  record's before and after values. revert() reads them back by batch id, so no journal
  file has to leave the server and a lost log line cannot lose the undo data.
  No value of a client tech detail is ever printed or readable in the audit log: the
  March 2026 import put remote-access IDs in other columns too, so every field of that
  table counts as sensitive. Their journal is sealed (record_corrections_seal).

REVERT
  Newest change first, one group at a time, only while the changed fields still hold
  the values the run wrote; otherwise the group is reported as changed_since_apply.
  Because nothing is deleted, a created contact is set inactive (and loses the
  main-contact flag), a created opportunity is archived (is_active False) and a created
  zone link is closed on its start date. A created record that was edited or used since
  is left alone.
  An undo first closes the batch id for good (one AuditLog row, model_name
  CLOSED_BATCH). A job that uses the id and is still waiting or running can then write
  nothing more: it checks the mark inside each group's transaction, under a lock both
  sides take. So a run that stopped before writing can be undone like any other: there is
  nothing to restore, and nothing can follow.
"""
import re
import uuid
from collections import Counter, OrderedDict
from dataclasses import dataclass, field as dc_field
from datetime import date, datetime

from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db import DatabaseError, connection, models, transaction
from django.utils import timezone

from crm_app.models import (
    AuditLog, ClientTechDetail, Company, Contact, Contract, ContractZone, Opportunity, Quote, User, Zone,
)
from crm_app.services import record_corrections_seal as seal

COMMAND = 'apply_record_corrections'
FILE_FORMAT = 'record-corrections/v1'
CLOSED_BATCH = 'RecordCorrectionsBatch'  # AuditLog.model_name of the mark that ends a batch id

MODELS = {
    'company': Company, 'contact': Contact, 'opportunity': Opportunity, 'quote': Quote,
    'tech_detail': ClientTechDetail, 'contract_zone': ContractZone,
}

# The fields a file may set. Not here on purpose: soundtrack_account_id (it decides what
# the Soundtrack sync does) and billing_entity (it decides who invoices the client).
FIELDS = {
    'company': {
        'contracted_product', 'contracted_zone_count', 'contracted_synced_at',
        'address_line1', 'tax_id', 'legal_entity_name', 'industry',
    },
    'opportunity': {
        'stage', 'expected_value', 'actual_close_date', 'service_type', 'owner',
        'deal_kind', 'market', 'zone_count', 'currency', 'lost_reason', 'is_partner', 'partner_company',
        'lead_source', 'next_step',
    },
    'tech_detail': {
        'anydesk_id', 'teamviewer_id', 'ultraviewer_id', 'other_remote_id', 'soundcard_channel',
        'system_type', 'bms_license', 'additional_hardware',
        'pc_name', 'pc_make', 'pc_model', 'pc_type', 'operating_system', 'os_type', 'ram',
        'cpu_type', 'cpu_speed', 'cpu_cores', 'hdd_c', 'hdd_d', 'network_type',
        'amplifiers', 'distribution', 'speakers', 'other_equipment',
    },
}
# Fields that arrive with the sales overview change (migration 0110_sales_overview_fields).
SALES_OVERVIEW_FIELDS = {
    'deal_kind', 'market', 'zone_count', 'currency', 'lost_reason', 'is_partner', 'partner_company', 'duplicate_of',
    'next_step',
}
EMAIL_SETTINGS = {
    'receives_notifications', 'receives_renewal_emails', 'receives_seasonal_emails', 'receives_payment_emails',
    'receives_quarterly_emails', 'receives_quote_emails', 'receives_contract_emails', 'receives_invoice_emails',
}
CONTACT_FIELDS = {'name', 'email', 'contact_type', 'title', 'is_primary'} | EMAIL_SETTINGS
CONTRACTED_FIGURES = {'contracted_product', 'contracted_zone_count'}
SENSITIVE_MODELS = {'tech_detail'}
# Values that may be shown in the output; every other value is only said to change.
PRINTABLE = {
    'contracted_product', 'contracted_zone_count', 'contracted_synced_at', 'industry', 'stage', 'expected_value',
    'actual_close_date',
    'service_type', 'deal_kind', 'market', 'zone_count', 'currency', 'lost_reason', 'is_partner', 'duplicate_of',
    'opportunity', 'is_active', 'is_primary', 'start_date', 'end_date', 'contact_type',
    'company', 'contract', 'zone', 'owner', 'partner_company',  # record ids
} | EMAIL_SETTINGS
HIDDEN = '[value not shown]'

_TOP_KEYS = {'format', 'list', 'entries'}
_COMMON = {'op', 'group', 'evidence'}
_OP_KEYS = {
    'set_fields': ({'model', 'record_id', 'changes'}, {'requires'}),
    'create_contact': ({'company_id', 'contact'}, {'replaces_primary_id'}),
    'deactivate_contact': ({'contact_id', 'expected_email', 'note'}, {'needs_other_contact', 'successor_email'}),
    'mark_duplicate': ({'opportunity_id', 'kept_id', 'expected', 'actual_close_date', 'quote_ids'}, set()),
    'link_zone': ({'contract_id', 'zone_id', 'expected'}, {'moves_from'}),
    'create_opportunity': ({'company_id', 'opportunity'}, set()),
}
_GROUP_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9:._-]{0,79}')
_MAX_ENTRIES = 5000
_EVIDENCE_MAX = 1000
_NOTE_MAX = 500


class Malformed(Exception):
    """The file cannot be used. The message never quotes a value."""


class Stopped(Exception):
    """The run stopped; nothing further is written."""


class Refused(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Change:
    """One row to write. Values are JSON-safe; ``None`` is blank."""
    model: str
    pk: str            # '' for a row still to be created
    op: str
    evidence: str
    values: dict       # {field: [before, after]}; before is None for a new row
    updated_at: str = ''

    @property
    def sensitive(self):
        return self.model in SENSITIVE_MODELS


@dataclass
class GroupPlan:
    group: str
    outcome: str = 'apply'   # apply | already_applied | <refusal reason>
    changes: list = dc_field(default_factory=list)
    notes: list = dc_field(default_factory=list)
    no_main_contact: list = dc_field(default_factory=list)  # company ids, after a contact was set inactive

    def fingerprint(self):
        return [self.group, self.outcome,
                [[c.model, c.pk, c.op, c.values, c.updated_at] for c in self.changes]]


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def _uuid(value, where):
    try:
        if not isinstance(value, str):
            raise ValueError
        return str(uuid.UUID(value))
    except ValueError:
        raise Malformed(f'{where}: not a UUID') from None


def _line(value, where, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise Malformed(f'{where}: want one line of 1-{limit} printable characters')
    return value


def _keys(raw, required, optional, where):
    if not isinstance(raw, dict):
        raise Malformed(f'{where}: must be an object')
    if required - set(raw):
        raise Malformed(f'{where}: missing keys {sorted(required - set(raw))}')
    if set(raw) - required - optional:
        raise Malformed(f'{where}: has {len(set(raw) - required - optional)} unknown key(s)')


def _scalar(value, where):
    if value is not None and not isinstance(value, (str, bool, int)):
        raise Malformed(f'{where}: want a string, true/false, a whole number or null')
    if isinstance(value, str) and '\0' in value:
        raise Malformed(f'{where}: contains a NUL character')
    return None if value == '' else value


def _records(e):
    """The records an entry changes or creates in; each may appear in one group only."""
    op = e['op']
    if op == 'set_fields':
        return {(e['model'], e['record_id'])}
    if op == 'create_contact':
        replaced = e.get('replaces_primary_id')
        return {('contacts of company', e['company_id'])} | ({('contact', replaced)} if replaced else set())
    if op == 'deactivate_contact':
        return {('contact', e['contact_id'])}
    if op == 'mark_duplicate':
        return {('opportunity', e['opportunity_id'])} | {('quote', q) for q in e['quote_ids']}
    if op == 'link_zone':
        return {('contract', e['contract_id']), ('zone', e['zone_id'])}
    return {('new opportunity', e['company_id'], e['opportunity']['name'].strip().lower())}


def parse(data):
    """Validate a decoded file. Returns (list label, OrderedDict group -> entries)."""
    _keys(data, _TOP_KEYS, set(), 'top level')
    if data['format'] != FILE_FORMAT:
        raise Malformed(f'format must be {FILE_FORMAT!r}')
    if not isinstance(data['list'], str) or not _GROUP_RE.fullmatch(data['list']):
        raise Malformed(f'list must match {_GROUP_RE.pattern}')
    if not isinstance(data['entries'], list) or not 0 < len(data['entries']) <= _MAX_ENTRIES:
        raise Malformed(f'entries must be a list of 1-{_MAX_ENTRIES} items')

    groups, owner_of = OrderedDict(), {}
    for index, raw in enumerate(data['entries']):
        where = f'entry {index}'
        op = raw.get('op') if isinstance(raw, dict) else None
        if not isinstance(op, str) or op not in _OP_KEYS:
            raise Malformed(f'{where}: op must be one of {sorted(_OP_KEYS)}')
        required, optional = _OP_KEYS[op]
        _keys(raw, required | _COMMON, optional, where)
        e = dict(raw)
        if not isinstance(e['group'], str) or not _GROUP_RE.fullmatch(e['group']):
            raise Malformed(f'{where}: group must match {_GROUP_RE.pattern}')
        _line(e['evidence'], f'{where} evidence', _EVIDENCE_MAX)
        for key in ('record_id', 'company_id', 'contact_id', 'opportunity_id', 'kept_id', 'contract_id',
                    'zone_id', 'replaces_primary_id'):
            if key in e:
                e[key] = _uuid(e[key], f'{where} {key}')
        getattr(_Shape, op)(e, where)
        for record in _records(e):
            if owner_of.setdefault(record, e['group']) != e['group']:
                raise Malformed(f'{where}: its {record[0]} also appears in another group')
            if op == 'create_opportunity' and any(record in _records(m) for m in groups.get(e['group'], [])):
                raise Malformed(f'{where}: the same new opportunity appears twice')
        groups.setdefault(e['group'], []).append(e)
    return data['list'], groups


class _Shape:
    """Checks of the op-specific keys, in place."""

    @staticmethod
    def set_fields(e, where):
        if e['model'] not in FIELDS:
            raise Malformed(f'{where}: model must be one of {sorted(FIELDS)}')
        if not isinstance(e['changes'], list) or not e['changes']:
            raise Malformed(f'{where}: changes must be a non-empty list')
        changes, seen = [], set()
        for change in e['changes']:
            _keys(change, {'field', 'expected', 'new'}, set(), f'{where} change')
            name = change['field']
            if not isinstance(name, str) or name not in FIELDS[e['model']]:
                raise Malformed(f'{where}: a field of this change may not be set on {e["model"]} with this command')
            if name in seen:
                raise Malformed(f'{where}: {name} appears twice')
            seen.add(name)
            old, new = (_scalar(change[k], f'{where} {name}') for k in ('expected', 'new'))
            if old == new:
                raise Malformed(f'{where}: {name} has the same expected and new value')
            changes.append({'field': name, 'expected': old, 'new': new})
        e['changes'] = changes
        if not isinstance(e.setdefault('requires', {}), dict) or not set(e['requires']) <= FIELDS[e['model']] - seen:
            raise Malformed(f'{where}: requires must name other fields of {e["model"]}')
        e['requires'] = {k: _scalar(v, f'{where} requires {k}') for k, v in e['requires'].items()}

    @staticmethod
    def create_contact(e, where):
        _keys(e['contact'], {'name', 'email', 'contact_type'}, CONTACT_FIELDS, f'{where} contact')
        contact = {k: _scalar(v, f'{where} contact {k}') for k, v in e['contact'].items()}
        contact.setdefault('is_primary', False)
        for name in sorted({'is_primary', *EMAIL_SETTINGS} & set(contact)):
            if not isinstance(contact[name], bool):
                raise Malformed(f'{where}: {name} must be true or false')
        if e.get('replaces_primary_id') and not contact['is_primary']:
            raise Malformed(f'{where}: replaces_primary_id needs is_primary true')
        e['contact'] = contact

    @staticmethod
    def deactivate_contact(e, where):
        _line(e['note'], f'{where} note', _NOTE_MAX)
        if not isinstance(e['expected_email'], str):
            raise Malformed(f'{where}: expected_email must be a string')
        if not isinstance(e.get('needs_other_contact', False), bool):
            raise Malformed(f'{where}: needs_other_contact must be true or false')
        if not isinstance(e.get('successor_email', '-'), str) or not e.get('successor_email', '-').strip():
            raise Malformed(f'{where}: successor_email must be an address')

    @staticmethod
    def mark_duplicate(e, where):
        _keys(e['expected'], {'stage', 'lost_reason'}, set(), f'{where} expected')
        e['expected'] = {k: _scalar(v, f'{where} expected {k}') for k, v in e['expected'].items()}
        if not isinstance(e['quote_ids'], list):
            raise Malformed(f'{where}: quote_ids must be a list')
        e['quote_ids'] = sorted({_uuid(q, f'{where} quote_ids') for q in e['quote_ids']})
        if not _scalar(e['actual_close_date'], f'{where} actual_close_date'):
            raise Malformed(f'{where}: a duplicate needs an actual_close_date')
        if e['kept_id'] == e['opportunity_id']:
            raise Malformed(f'{where}: an opportunity cannot be a duplicate of itself')

    @staticmethod
    def link_zone(e, where):
        _keys(e['expected'], {'status', 'start_date', 'end_date'}, set(), f'{where} expected')
        e['expected'] = {k: _scalar(v, f'{where} expected {k}') for k, v in e['expected'].items()}
        if 'moves_from' in e:
            old = e['moves_from']
            _keys(old, {'contract_id', 'status', 'end_date'}, set(), f'{where} moves_from')
            e['moves_from'] = {'contract_id': _uuid(old['contract_id'], f'{where} moves_from contract_id'),
                               'status': old['status'], 'end_date': old['end_date']}

    @staticmethod
    def create_opportunity(e, where):
        _keys(e['opportunity'], {'name', 'stage'}, FIELDS['opportunity'], f'{where} opportunity')
        opportunity = {k: _scalar(v, f'{where} opportunity {k}') for k, v in e['opportunity'].items()}
        if not isinstance(opportunity['name'], str) or not opportunity['name'].strip():
            raise Malformed(f'{where}: the opportunity needs a name')
        if opportunity['stage'] != 'Won' or not opportunity.get('actual_close_date'):
            raise Malformed(f'{where}: only Won opportunities with an actual_close_date can be created')
        e['opportunity'] = opportunity


# --------------------------------------------------------------------------
# values
# --------------------------------------------------------------------------

def _model_field(model, name):
    try:
        return MODELS[model]._meta.get_field(name)
    except FieldDoesNotExist:
        raise Refused(f'field_not_available:{name}') from None


def _plain(f, value):
    """A database value as stored in plans and journals. Blank is None."""
    if value is None or value == '':
        return None
    if isinstance(f, models.DecimalField):
        return str(f.to_python(value).quantize(f.to_python('1').scaleb(-f.decimal_places)))
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value) if isinstance(value, uuid.UUID) else value


def _typed(f, value):
    """A plain value as Python wants it for the field, without checking it."""
    if value is None:
        text = isinstance(f, (models.CharField, models.TextField))
        return '' if text and not f.null else None
    return value if isinstance(f, models.ForeignKey) else f.to_python(value)


def _checked(f, value):
    """The file's value, validated against the field, as a plain value."""
    try:
        if isinstance(f, models.ForeignKey):
            if value is None:
                return None
            target = _uuid(value, f.name)
            rows = f.related_model.objects.filter(pk=target)
            if f.related_model is User:
                rows = rows.filter(is_active=True)
            if not rows.exists():
                raise Refused(f'{f.name}_not_found')
            return target
        plain = _plain(f, f.clean(_typed(f, value), None))
        if isinstance(plain, int) and plain < 0:
            raise Refused(f'invalid_value:{f.name}')
        return plain
    except ValidationError as exc:
        kind = 'value_not_available' if any(x.code == 'invalid_choice' for x in exc.error_list) else 'invalid_value'
        raise Refused(f'{kind}:{f.name}') from None
    except (Malformed, TypeError, ValueError, ArithmeticError):
        raise Refused(f'invalid_value:{f.name}') from None


def _read(f, value):
    """The file's expected value as a plain value; it only has to be readable."""
    try:
        if value is None or isinstance(f, models.ForeignKey):
            return value
        return _plain(f, f.to_python(value))
    except (ValidationError, TypeError, ValueError, ArithmeticError):
        raise Refused(f'invalid_value:{f.name}') from None


def _current(row, f):
    return _plain(f, getattr(row, f.attname))


def _check_duplicate_mark(row, values):
    """Refuse a stage or lost_reason that Opportunity.save() and duplicate_problem() would not leave.

    ``values`` are the new values by field; ``row`` is the deal as it is, or None for a new one.
    """
    if not {'stage', 'lost_reason'} & set(values):
        return
    stage, reason, kept = (
        values[name] if name in values else getattr(row, attname, None)
        for name, attname in (('stage', 'stage'), ('lost_reason', 'lost_reason'), ('duplicate_of', 'duplicate_of_id')))
    if kept and (stage != 'Lost' or reason != 'duplicate'):
        raise Refused('deal_is_marked_as_duplicate')
    if reason == 'duplicate' and not kept:
        raise Refused('duplicate_needs_the_kept_deal')
    if reason and stage != 'Lost':
        raise Refused('lost_reason_on_a_deal_that_is_not_lost')


# --------------------------------------------------------------------------
# planning (reads only)
# --------------------------------------------------------------------------

class Planner:
    def __init__(self, groups):
        self.groups = groups
        entries = [e for members in groups.values() for e in members]
        self.deactivated = {e['contact_id'] for e in entries if e['op'] == 'deactivate_contact'}
        self.duplicates = {e['opportunity_id'] for e in entries if e['op'] == 'mark_duplicate'}
        self.created = []  # opportunities created by this run
        self.lock = False

    def plan_group(self, group):
        plan = GroupPlan(group)
        try:
            for e in self.groups[group]:
                plan.changes += getattr(self, e['op'])(e, plan)
            touched = Counter((c.model, c.pk, f) for c in plan.changes if c.pk for f in c.values)
            if any(n > 1 for n in touched.values()):
                raise Refused('field_changed_twice')
            self._main_contacts(plan)
        except Refused as refused:
            return GroupPlan(group, refused.reason)
        if not plan.changes:
            plan.outcome = 'already_applied'
        return plan

    def _main_contacts(self, plan):
        """Note the companies that have no active main contact once this group is written."""
        leaving = [e['contact_id'] for e in self.groups[plan.group] if e['op'] == 'deactivate_contact']
        for company in sorted(set(map(str, Contact.objects.filter(pk__in=leaving).values_list('company', flat=True)))):
            state = {str(pk): (active, main) for pk, active, main in
                     Contact.objects.filter(company=company).values_list('pk', 'is_active', 'is_primary')}
            for change in plan.changes:
                after = {name: new for name, (_, new) in change.values.items()}
                if change.model == 'contact' and (change.pk in state or after.get('company') == company):
                    active, main = state.get(change.pk, (True, False))
                    state[change.pk] = (after.get('is_active', active), after.get('is_primary', main))
            if (True, True) not in state.values():
                plan.no_main_contact.append(company)

    def _get(self, model, pk, reason=None):
        rows = model.objects.filter(pk=pk)
        row = (rows.select_for_update() if self.lock else rows).first()
        if row is None:
            raise Refused(reason or f'{model._meta.model_name}_not_found')
        return row

    @staticmethod
    def _update(e, model, row, values):
        return Change(model, str(row.pk), e['op'], e['evidence'], values, row.updated_at.isoformat())

    def set_fields(self, e, plan):
        row = self._get(MODELS[e['model']], e['record_id'])
        values, already = {}, []
        for name, value in e['requires'].items():
            f = _model_field(e['model'], name)
            if _current(row, f) != _read(f, value):
                raise Refused(f'required_value_missing:{name}')
        for change in e['changes']:
            f = _model_field(e['model'], change['field'])
            new, now = _checked(f, change['new']), _current(row, f)
            expected = _read(f, change['expected'])
            if isinstance(f, models.BooleanField) and expected is None:
                expected = False
            if now == new:
                already.append(f.name)
            elif now == expected:
                values[f.name] = [now, new]
            else:
                raise Refused(f'expected_value_differs:{f.name}')
        if values.get('stage', ['', ''])[1] in ('Won', 'Lost') and not (
                values['actual_close_date'][1] if 'actual_close_date' in values else row.actual_close_date):
            raise Refused('close_date_missing')
        if CONTRACTED_FIGURES & set(values) and 'contracted_synced_at' not in {c['field'] for c in e['changes']}:
            raise Refused('contracted_synced_at_missing')
        if e['model'] == 'opportunity':
            _check_duplicate_mark(row, {name: new for name, (_, new) in values.items()})
        if already and values:
            plan.notes.append(f'{e["model"]} {row.pk}: already right: {", ".join(already)}')
        return [self._update(e, e['model'], row, values)] if values else []

    def create_contact(self, e, plan):
        company = self._get(Company, e['company_id'])
        new = {name: _checked(_model_field('contact', name), value) for name, value in e['contact'].items()}
        same = Contact.objects.filter(company=company, email__iexact=new['email']).order_by('pk').first()
        if same is not None:
            if same.is_active and same.name == new['name']:
                return []
            raise Refused('contact_exists' if same.is_active else 'contact_exists_but_inactive')
        changes, replaced = [], e.get('replaces_primary_id')
        if new['is_primary']:
            holders = Contact.objects.filter(company=company, is_primary=True).exclude(pk=replaced)
            if holders.exists():
                raise Refused('company_has_another_main_contact')
        if replaced:
            old = self._get(Contact, replaced)
            if old.company_id != company.pk or not old.is_primary:
                raise Refused('main_contact_changed')
            changes.append(self._update(e, 'contact', old, {'is_primary': [True, False]}))
        values = {'company': [None, str(company.pk)], **{k: [None, v] for k, v in new.items()}}
        return changes + [Change('contact', '', e['op'], e['evidence'], values)]

    def deactivate_contact(self, e, plan):
        contact = self._get(Contact, e['contact_id'])
        if (contact.email or '').strip().lower() != e['expected_email'].strip().lower():
            raise Refused('expected_value_differs:email')
        others = Contact.objects.filter(company_id=contact.company_id, is_active=True).exclude(pk__in=self.deactivated)
        values = {}
        if contact.is_active:
            if e.get('needs_other_contact') and not others.exclude(email='').exists():
                raise Refused('no_other_active_contact')
            notes = f'{contact.notes.rstrip()}\n{e["note"]}' if contact.notes.strip() else e['note']
            values = {'is_active': [True, False],
                      'notes': [_plain(_model_field('contact', 'notes'), contact.notes), notes]}
        if contact.is_primary:
            values['is_primary'] = [True, False]
        changes = [self._update(e, 'contact', contact, values)] if values else []
        if 'successor_email' in e:
            found = others.filter(email__iexact=e['successor_email'].strip()).values_list('pk', flat=True).first()
            if found is None:
                raise Refused('successor_not_found_or_inactive')
            new = self._get(Contact, found)
            if Contact.objects.filter(company_id=contact.company_id, is_primary=True).exclude(
                    pk__in=[contact.pk, new.pk]).exists():
                raise Refused('company_has_another_main_contact')
            if not new.is_primary:
                changes.append(self._update(e, 'contact', new, {'is_primary': [False, True]}))
        return changes

    def mark_duplicate(self, e, plan):
        link, reason = _model_field('opportunity', 'duplicate_of'), _model_field('opportunity', 'lost_reason')
        stage = _model_field('opportunity', 'stage')
        kept = self._get(Opportunity, e['kept_id'], 'kept_opportunity_not_found')
        row = self._get(Opportunity, e['opportunity_id'])
        if str(kept.pk) in self.duplicates or kept.duplicate_of_id or kept.lost_reason == 'duplicate' \
                or not kept.is_active:
            raise Refused('kept_opportunity_is_not_kept')
        quotes = Quote.objects.filter(opportunity=row).order_by('pk')
        quotes = list(quotes.select_for_update() if self.lock else quotes)
        target = {'stage': 'Lost', 'lost_reason': _checked(reason, 'duplicate'), 'duplicate_of': str(kept.pk)}
        now = {'stage': _current(row, stage), 'lost_reason': _current(row, reason), 'duplicate_of': _current(row, link)}
        if now == target and not quotes:
            return []
        if (now['stage'], now['lost_reason'], now['duplicate_of']) \
                != (e['expected']['stage'], e['expected']['lost_reason'], None):
            raise Refused('expected_value_differs:stage_or_lost_reason_or_duplicate_of')
        if Opportunity.objects.filter(duplicate_of=row).exists():
            raise Refused('other_deals_are_duplicates_of_this_one')
        if sorted(str(q.pk) for q in quotes) != e['quote_ids']:
            raise Refused('quotes_changed')
        if any(q.company_id != kept.company_id for q in quotes):
            raise Refused('quote_belongs_to_another_company')
        if kept.deal_kind == 'prospecting' and any(q.quote_type != 'renewal' for q in quotes):
            # Quote.save() would make the lead a real deal; a list has to say so itself.
            raise Refused('kept_opportunity_is_a_prospecting_lead')
        if row.contracts.exists():
            raise Refused('duplicate_has_contracts')
        moved = [self._update(e, 'quote', q, {'opportunity': [str(row.pk), str(kept.pk)]}) for q in quotes]
        if row.actual_close_date is None:
            closed = _model_field('opportunity', 'actual_close_date')
            now['actual_close_date'], target['actual_close_date'] = None, _checked(closed, e['actual_close_date'])
        return moved + [self._update(e, 'opportunity', row, {k: [now[k], v] for k, v in target.items() if now[k] != v})]

    def link_zone(self, e, plan):
        contract = self._get(Contract, e['contract_id'])
        zone = self._get(Zone, e['zone_id'])
        if ContractZone.objects.filter(contract=contract, zone=zone, is_active=True).exists():
            return []
        state = {'status': contract.status, 'start_date': contract.start_date.isoformat(),
                 'end_date': contract.end_date.isoformat() if contract.end_date else None}
        if state != e['expected'] or contract.status != 'Active':
            raise Refused('contract_changed_or_not_active')
        if zone.company_id != contract.company_id:
            raise Refused('zone_belongs_to_another_company')
        if zone.is_orphaned or zone.status == 'cancelled':
            raise Refused('zone_is_orphaned_or_cancelled')
        mine = [m['zone_id'] for m in self.groups[e['group']] if m['op'] == 'link_zone'
                and m['contract_id'] == e['contract_id']]
        if contract.contract_zones.exclude(zone_id__in=mine).exists():
            raise Refused('contract_has_zone_links')
        if zone.zone_contracts.filter(contract=contract).exists():
            raise Refused('contract_has_an_ended_link_to_this_zone')
        closed = self._close_old_link(e, contract, zone) if 'moves_from' in e else []
        if zone.zone_contracts.filter(is_active=True).exclude(pk__in=[c.pk for c in closed]).exists():
            raise Refused('zone_is_linked_to_another_contract')
        return closed + [Change('contract_zone', '', e['op'], e['evidence'], {
            'contract': [None, str(contract.pk)], 'zone': [None, str(zone.pk)],
            'start_date': [None, state['start_date']]}, contract.updated_at.isoformat())]

    def _close_old_link(self, e, contract, zone):
        """The change that ends the zone's link to a term that is over. The term itself is not changed."""
        moves = e['moves_from']
        old = self._get(Contract, moves['contract_id'], 'old_contract_not_found')
        if old.company_id != contract.company_id:
            raise Refused('old_contract_belongs_to_another_company')
        if (old.status, old.end_date.isoformat() if old.end_date else None) != (moves['status'], moves['end_date']):
            raise Refused('old_contract_changed')
        if old.status not in ('Expired', 'Cancelled', 'Renewed') or not old.end_date \
                or old.end_date >= contract.start_date:
            raise Refused('old_contract_has_not_ended')
        found = zone.zone_contracts.filter(contract=old, is_active=True).values_list('pk', flat=True).first()
        if found is None:
            raise Refused('zone_is_not_linked_to_the_old_contract')
        link = self._get(ContractZone, found)
        if link.start_date > old.end_date:
            raise Refused('old_link_starts_after_its_contract')
        now, end = _current(link, _model_field('contract_zone', 'end_date')), old.end_date.isoformat()
        return [self._update(e, 'contract_zone', link, {
            'is_active': [True, False], **({'end_date': [now, end]} if now != end else {})})]

    def create_opportunity(self, e, plan):
        company = self._get(Company, e['company_id'])
        new = {name: _checked(_model_field('opportunity', name), value) for name, value in e['opportunity'].items()}
        _check_duplicate_mark(None, new)
        known = Opportunity.objects.filter(company=company).exclude(pk__in=self.created)
        same = known.filter(name__iexact=new['name']).order_by('pk').first()
        if same is not None:
            if same.is_active and all(_current(same, _model_field('opportunity', k)) == v for k, v in new.items()):
                return []
            raise Refused('opportunity_with_this_name_exists')
        if new.get('expected_value') and known.filter(
                stage='Won', expected_value=new['expected_value'],
                actual_close_date=new['actual_close_date']).exists():
            raise Refused('similar_won_opportunity_exists')
        values = {'company': [None, str(company.pk)], **{k: [None, v] for k, v in new.items()}}
        return [Change('opportunity', '', e['op'], e['evidence'], values)]


def make_plan(groups):
    """(planner, [GroupPlan]) for a parsed file. Reads only."""
    planner = Planner(groups)
    return planner, [planner.plan_group(group) for group in groups]


def plan_hash(label, plans):
    return seal.keyed_hash([COMMAND, label, [p.fingerprint() for p in plans]])


# --------------------------------------------------------------------------
# writing
# --------------------------------------------------------------------------

def _shown(change, name, value):
    if value is None:
        return '[blank]'
    return value if name in PRINTABLE and not change.sensitive else HIDDEN


def _write(change, meta, actor):
    """Write one row and its audit entry. Runs inside the group's transaction."""
    model, now = MODELS[change.model], timezone.now()
    typed = {}
    for name, (_, after) in change.values.items():
        f = model._meta.get_field(name)
        typed[f.attname] = _typed(f, after)
    journal = {'model': change.model, 'before': {k: v[0] for k, v in change.values.items()},
               'after': {k: v[1] for k, v in change.values.items()}}
    if change.pk:
        action, pk = 'UPDATE', change.pk
        if change.model == 'opportunity' and 'stage' in change.values:  # as Opportunity.save() does
            typed['stage_changed_at'] = now
            before = model.objects.values_list('stage_changed_at', flat=True).get(pk=pk)
            journal['before']['stage_changed_at'] = before.isoformat() if before else None
            journal['after']['stage_changed_at'] = now.isoformat()
        if model.objects.filter(pk=pk).update(**typed, updated_at=now) != 1:
            raise Stopped('a record disappeared while it was being written')
    else:
        action, row = 'CREATE', model(**typed)
        row.save(force_insert=True)
        row.refresh_from_db()
        pk = str(row.pk)
        journal['created_updated_at'] = row.updated_at.isoformat()
    AuditLog.objects.create(
        user=actor, action=action, model_name=model.__name__, record_id=pk,
        changes={name: {'old': _audit_value(change, old), 'new': _audit_value(change, new)}
                 for name, (old, new) in change.values.items()},
        additional_data={
            **meta, 'op': change.op, 'evidence': change.evidence, 'timestamp': now.isoformat(),
            'action': f'Record correction: {change.op}',
            **({'sealed_journal': seal.seal(journal)} if change.sensitive else {'journal': journal}),
        },
    )
    return pk


def _audit_value(change, value):
    return HIDDEN if change.sensitive and value is not None else value


def apply(label, groups, expected_hash, batch_id, actor=None, report=lambda plan, outcome: None):
    """Apply a parsed file whose plan still has ``expected_hash``.

    ``report`` is called after each group with its plan and outcome. Raises Stopped when
    anything differs from the dry run; groups reported before that stay applied.
    """
    planner, plans = make_plan(groups)
    if plan_hash(label, plans) != expected_hash:
        raise Stopped('the plan differs from the dry run: the file or a record changed. Nothing was written; '
                      'run the dry run again')
    planner.lock = True
    for plan in plans:
        if plan.outcome != 'apply':
            report(plan, plan.outcome)
            continue
        meta = {'command': COMMAND, 'mode': 'apply', 'batch_id': batch_id, 'list': label, 'group': plan.group}
        created = []
        try:
            with transaction.atomic():
                _lock_batch(batch_id)
                if _closed(batch_id):
                    raise Stopped('this batch was undone or closed; nothing more is written')
                if planner.plan_group(plan.group).fingerprint() != plan.fingerprint():
                    raise Stopped(f'group {plan.group} changed during the run')
                for seq, change in enumerate(plan.changes):
                    pk = _write(change, {**meta, 'seq': seq}, actor)
                    if not change.pk and change.model == 'opportunity':
                        created.append(pk)
        except DatabaseError as exc:
            # Only the class: a database message can quote the row's values.
            raise Stopped(f'group {plan.group} was not written ({exc.__class__.__name__})') from None
        planner.created += created
        report(plan, 'applied')


# --------------------------------------------------------------------------
# revert
# --------------------------------------------------------------------------

@dataclass
class Undo:
    audit_id: str
    seq: int
    model: str
    pk: str
    created: bool
    before: dict
    after: dict
    created_updated_at: str = ''
    evidence: str = ''


def _lock_batch(batch_id):
    """Until the end of the transaction, one of: a group of this batch is written, the batch is closed."""
    if connection.vendor == 'postgresql':  # SQLite has a single writer anyway
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'{COMMAND}:{batch_id}'])


def _closed(batch_id):
    return AuditLog.objects.filter(model_name=CLOSED_BATCH, record_id=batch_id).exists()


def batch_used(batch_id):
    return _closed(batch_id) or AuditLog.objects.filter(additional_data__command=COMMAND, additional_data__batch_id=batch_id).exists()


def load_batch(batch_id):
    """OrderedDict group -> [Undo], newest group first, and the list label."""
    rows = AuditLog.objects.filter(
        additional_data__command=COMMAND, additional_data__mode='apply', additional_data__batch_id=batch_id,
    ).order_by('-timestamp', '-pk')
    groups, label = OrderedDict(), None
    for row in rows:
        extra = row.additional_data
        label = extra['list']
        journal = seal.unseal(extra['sealed_journal']) if 'sealed_journal' in extra else extra['journal']
        groups.setdefault(extra['group'], []).append(Undo(
            str(row.pk), extra['seq'], journal['model'], row.record_id, row.action == 'CREATE',
            journal['before'], journal['after'], journal.get('created_updated_at', ''), extra['evidence']))
    for undos in groups.values():
        undos.sort(key=lambda u: -u.seq)
    return label, groups


def _undo_values(undo):
    """{field: [now expected, to restore]} for one journalled change."""
    if not undo.created:
        return {k: [undo.after[k], undo.before[k]] for k in undo.after}
    if undo.model == 'contract_zone':
        return {'is_active': [True, False], 'end_date': [None, undo.after['start_date']]}
    values = {'is_active': [True, False]}
    if undo.after.get('is_primary'):
        values['is_primary'] = [True, False]
    return values


def _in_use(row):
    """True when any other row points at this one."""
    for relation in row._meta.related_objects:
        if relation.related_model._base_manager.filter(**{relation.field.name: row.pk}).exists():
            return True
    return False


def plan_revert(group, undos, lock=False):
    plan = GroupPlan(group)
    done = 0
    try:
        for undo in undos:
            rows = MODELS[undo.model].objects.filter(pk=undo.pk)
            row = (rows.select_for_update() if lock else rows).first()
            if row is None:
                raise Refused('record_not_found')
            values = _undo_values(undo)
            now = {k: _current(row, _model_field(undo.model, k)) for k in values}
            if all(now[k] == v[1] for k, v in values.items()):
                done += 1
                continue
            differs = sorted(k for k, v in values.items() if now[k] != v[0])
            if differs or (undo.created and row.updated_at.isoformat() != undo.created_updated_at):
                raise Refused('changed_since_apply' + (':' + ','.join(differs) if differs else ''))
            if undo.created and undo.model == 'opportunity' and _in_use(row):
                raise Refused('created_record_is_in_use')
            # Somebody else may hold the role or the zone by now; giving it back would make two.
            mine = [u.pk for u in undos]
            if undo.model == 'contact' and values.get('is_primary', [0, False])[1] and Contact.objects.filter(
                    company_id=row.company_id, is_primary=True).exclude(pk__in=mine).exists():
                raise Refused('company_has_another_main_contact')
            if undo.model == 'contract_zone' and values.get('is_active', [0, False])[1] and ContractZone.objects.filter(
                    zone_id=row.zone_id, is_active=True).exclude(pk__in=mine).exists():
                raise Refused('zone_is_linked_to_another_contract')
            if undo.model == 'opportunity':
                _check_duplicate_mark(row, {k: before for k, (_, before) in values.items()})
            plan.changes.append(Change(undo.model, undo.pk, 'revert', undo.evidence, values,
                                       row.updated_at.isoformat()))
        if done and plan.changes:
            raise Refused('partly_reverted')
    except Refused as refused:
        return GroupPlan(group, refused.reason)
    if not plan.changes:
        plan.outcome = 'already_reverted'
    return plan


def make_revert_plan(groups):
    return [plan_revert(group, undos) for group, undos in groups.items()]


def revert(reverted_batch, expected_hash, batch_id, actor=None, report=lambda plan, outcome: None):
    """Close the batch id, then undo what it wrote. A batch that wrote nothing is only closed."""
    with transaction.atomic():
        _lock_batch(reverted_batch)
        label, groups = load_batch(reverted_batch)
        plans = make_revert_plan(groups)
        if plan_hash(f'revert:{reverted_batch}', plans) != expected_hash:
            raise Stopped('the plan differs from the dry run: a record changed, or the run wrote more since. '
                          'Nothing was written; run the dry run again')
        if not _closed(reverted_batch):
            AuditLog.objects.create(
                user=actor, action='UPDATE', model_name=CLOSED_BATCH, record_id=reverted_batch, changes={},
                additional_data={'command': COMMAND, 'mode': 'close', 'batch_id': batch_id,
                                 'reverted_batch_id': reverted_batch, 'list': label,
                                 'timestamp': timezone.now().isoformat(),
                                 'action': 'Record correction batch closed: nothing more can be written under it'})
    for plan in plans:
        if plan.outcome != 'apply':
            report(plan, plan.outcome)
            continue
        meta = {'command': COMMAND, 'mode': 'revert', 'batch_id': batch_id, 'reverted_batch_id': reverted_batch,
                'list': label, 'group': plan.group}
        try:
            with transaction.atomic():
                if plan_revert(plan.group, groups[plan.group], lock=True).fingerprint() != plan.fingerprint():
                    raise Stopped(f'group {plan.group} changed during the run')
                for seq, change in enumerate(plan.changes):
                    _write_revert(change, {**meta, 'seq': seq}, actor)
        except DatabaseError as exc:
            raise Stopped(f'group {plan.group} was not reverted ({exc.__class__.__name__})') from None
        report(plan, 'reverted')


def _write_revert(change, meta, actor):
    model, now = MODELS[change.model], timezone.now()
    typed = {}
    for name, (_, before) in change.values.items():
        f = model._meta.get_field(name)
        typed[f.attname] = _typed(f, before)
    if model.objects.filter(pk=change.pk).update(**typed, updated_at=now) != 1:
        raise Stopped('a record disappeared while it was being written')
    AuditLog.objects.create(
        user=actor, action='UPDATE', model_name=model.__name__, record_id=change.pk,
        changes={name: {'old': _audit_value(change, old), 'new': _audit_value(change, new)}
                 for name, (old, new) in change.values.items()},
        additional_data={**meta, 'op': 'revert', 'evidence': change.evidence, 'timestamp': now.isoformat(),
                         'action': 'Record correction reverted'},
    )


# --------------------------------------------------------------------------
# output
# --------------------------------------------------------------------------

def describe(change):
    """One line for the output. Shows only values of PRINTABLE fields, never of a tech detail."""
    parts = []
    for name, (old, new) in change.values.items():
        if change.pk:
            parts.append(f'{name} {_shown(change, name, old)} -> {_shown(change, name, new)}')
        else:
            parts.append(f'{name} {_shown(change, name, new)}')
    return f'{change.model} {change.pk or "(new)"}: ' + '; '.join(parts)


def explain(reason):
    """A sentence for refusals whose name does not say what to do."""
    kind, _, name = reason.partition(':')
    if kind == 'field_not_available':
        if name in SALES_OVERVIEW_FIELDS:
            return f'{name} does not exist in this version of the CRM; it arrives with the sales overview change'
        return f'{name} does not exist in this version of the CRM'
    if kind == 'close_date_missing':
        return 'a deal that moves to Won or Lost needs an actual_close_date'
    if kind == 'contracted_synced_at_missing':
        return 'contracted figures need the date they were checked'
    if kind == 'duplicate_needs_the_kept_deal':
        return 'use mark_duplicate, which names the deal that is kept and moves the quotes to it'
    if kind == 'deal_is_marked_as_duplicate':
        return ('the mark would stay on a deal that is not Lost with the reason duplicate; '
                'clear the mark in the CRM first')
    if kind == 'lost_reason_on_a_deal_that_is_not_lost':
        return 'clear lost_reason in the same entry'
    if kind == 'kept_opportunity_is_a_prospecting_lead':
        return 'a deal that gets a quote is no longer a prospecting lead; set its deal_kind first'
    if kind == 'required_value_missing':
        return f'apply the list that sets {name} first'
    if kind == 'value_not_available':
        return f'this version of the CRM does not know the value given for {name}'
    return ''
