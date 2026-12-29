"""Changes applied without a person: which ones, when they wait, and undoing them. Synthetic data only."""
import itertools
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.core import mail
from django.test import override_settings
from django.utils import timezone

from agent_inbox import auto_apply, policy
from agent_inbox.activities import record_activity
from agent_inbox.models import Activity, ChangeProposal
from agent_inbox.proposals import accept, create_proposal, reject, reopen, seen_version
from agent_inbox.tests.conftest import (
    PROPOSALS, activity_body, decide, iso_ago, make_user, session_client, token_client,
)
from agent_inbox.validation import ServiceError
from crm_app.models import (
    AuditLog, Company, Contact, Contract, EmailSequence, Invoice, Opportunity, ProspectEnrollment, ProspectSequence, Quote,
    SequenceEnrollment, Task,
)

pytestmark = pytest.mark.django_db

READER = 'mail-reader'
SITE, OTHER_SITE, THIRD_SITE = 'https://new.example.com', 'https://other.example.com', 'https://third.example.com'
OLD_SITE = 'https://riverside.example.com'
QUOTE = 'as written by the customer'
_numbers = itertools.count(1)


@pytest.fixture(autouse=True)
def automatic_on():
    """The switch is on, two agents and one mail reader are named, and our own details are known."""
    with override_settings(AGENT_AUTO_APPLY_ENABLED=True, AGENT_AUTO_APPLY_USERNAMES=['theo', 'lyra'],
                           AGENT_INBOX_TRUSTED_RECORDER_USERNAMES=[READER], CAPTURE_INTERNAL_DOMAINS=['ours.example.com'],
                           CAPTURE_INTERNAL_ADDRESSES=['our.desk@freemail.example.com'],
                           AGENT_INBOX_OWN_PHONE_NUMBERS=['+66 2 999 0000']):
        yield


def settle(*records):
    """Records last saved long before the evidence, with a history that says where their values came from."""
    long_ago = timezone.now() - timedelta(days=90)
    for record in records:
        type(record).objects.filter(pk=record.pk).update(updated_at=long_ago)
        record.refresh_from_db()
        names = [f.name for f in record._meta.concrete_fields if f.name in policy_fields()]
        row = AuditLog.objects.create(
            action='CREATE', model_name=type(record).__name__, record_id=str(record.pk),
            changes={name: {'old': None, 'new': as_text(getattr(record, name))} for name in names})
        AuditLog.objects.filter(pk=row.pk).update(timestamp=long_ago)


def policy_fields():
    return {field for targets in policy.CHANGE_CLASSES.values() for fields in targets.values() for field in fields}


def as_text(value):
    return None if value is None else str(value)


@pytest.fixture
def deal(company):
    row = Opportunity.objects.create(company=company, name='Example lobby', stage='Contacted')
    settle(row)
    return row


EMAIL_FLAGS = [f.name for f in Contact._meta.concrete_fields if f.name.startswith('receives_')]


@pytest.fixture
def quiet(company, contact):
    """A company and a contact who receives no email and has no special part, both settled."""
    Contact.objects.filter(pk=contact.pk).update(**dict.fromkeys(EMAIL_FLAGS, False))
    settle(company, contact)
    return company, contact


def emptied(contact, *fields):
    """The contact without these details: replacing a name, email or number waits, filling an empty one does not."""
    Contact.objects.filter(pk=contact.pk).update(**dict.fromkeys(fields or policy.REPLACING_NEEDS_CLICK, ''))
    contact.refresh_from_db()
    return contact


def captured(company, *, by=READER, via='job', quote=QUOTE, **overrides):
    """One message as the server's mail reader would record it."""
    n = next(_numbers)
    overrides.setdefault('body', f'Hello, {quote}. Regards')
    return record_activity(make_user(by), activity_body(
        company, idempotency_key=f'test:captured-{n:05d}', source_ref=f'msg-{n:05d}@mail.example.com',
        **overrides), via=via)[0]


def evidence(company, patch=None, **overrides):
    """A message that says every value of ``patch``, quoted."""
    quote = '; '.join([QUOTE, *(str(value) for value in (patch or {}).values() if value)])
    return {'evidence_quote': quote, 'activity_id': str(captured(company, quote=quote, **overrides).pk)}


def company_of(record):
    return getattr(record, 'company', record)


def update(user, record, patch, given=None, kind='field_update', **overrides):
    given = evidence(company_of(record), patch, **overrides) if given is None else given
    return create_proposal(user, {
        'kind': kind, 'target_collection': type(record).__name__.lower(), 'target_id': str(record.pk),
        'patch': patch, **given,
    }, via='job')[0]


def create(user, kind, company, patch, given=None, **overrides):
    given = evidence(company, patch, **overrides) if given is None else given
    return create_proposal(user, {'kind': kind, 'company_id': str(company.pk), 'patch': patch, **given},
                           via='job')[0]


def signed_in(user):
    """A website sign-in, as auth_method recognises it (a user and no token)."""
    return SimpleNamespace(user=user, auth=None, META={}, GET={}, method='POST', path='')


def undo(user, proposal, note='Wrong number', **body):
    return auto_apply.undo(signed_in(user), proposal.pk,
                           {'note': note, 'seen_version': seen_version(proposal), **body})


def reject_it(user, proposal):
    return reject(signed_in(user), proposal.pk, {'reason': 'Wrong', 'seen_version': seen_version(proposal)})


def waiting(user, *args, **kwargs):
    """The same, stored while the switch is off."""
    with override_settings(AGENT_AUTO_APPLY_ENABLED=False):
        return update(user, *args, **kwargs)


# ------------------------------------------------------------------ the switch and who may


@pytest.mark.parametrize('value', [False, None, 'True', 1, 'yes'])
def test_anything_but_a_real_true_leaves_the_change_waiting(agent, quiet, value):
    company, _ = quiet
    with override_settings(AGENT_AUTO_APPLY_ENABLED=value):
        proposal = update(agent, company, {'website': SITE})
    company.refresh_from_db()
    assert (proposal.status, proposal.wait_code) == ('proposed', 'switched_off')
    assert company.website == OLD_SITE and proposal.auto_applied_at is None


def test_the_switch_is_off_and_the_lists_are_empty_by_default():
    from bmasia_crm import settings as configured
    assert configured.AGENT_AUTO_APPLY_ENABLED is False
    assert configured.AGENT_AUTO_APPLY_DAILY_CAP == '100'
    for name in ('AGENT_AUTO_APPLY_USERNAMES', 'AGENT_INBOX_TRUSTED_RECORDER_USERNAMES',
                 'AGENT_INBOX_OWN_PHONE_NUMBERS'):
        assert getattr(configured, name) == []


def test_turning_the_switch_on_does_not_release_what_waits(agent, quiet):
    company, _ = quiet
    held = waiting(agent, company, {'website': SITE})
    again = update(agent, company, {'website': SITE})
    assert again.pk == held.pk and again.status == 'proposed'


@pytest.mark.parametrize('names', [None, [], '', ['someone-else']])
def test_no_agent_qualifies_until_it_is_named(agent, quiet, names):
    company, _ = quiet
    with override_settings(AGENT_AUTO_APPLY_USERNAMES=names):
        assert not policy.may_apply_automatically(agent)
        assert update(agent, company, {'website': SITE}).wait_code == 'not_an_agent'


def test_a_name_on_the_list_must_be_an_active_agent_account(quiet, agent):
    company, _ = quiet
    account = make_user('headless-admin', role='Admin')
    token_client(account)
    with override_settings(AGENT_AUTO_APPLY_USERNAMES=['headless-admin', 'ruby', 'theo']):
        assert policy.is_agent_account(account) and not policy.may_apply_automatically(account)
        assert update(account, company, {'website': SITE}).wait_code == 'not_an_agent'
        assert not policy.may_apply_automatically(make_user('ruby', role='Admin')), 'retired'
        agent.is_active = False
        assert not policy.may_apply_automatically(agent)


def test_a_service_user_that_reads_and_proposes_is_enough_without_a_request(quiet):
    """The shape Part C will have: one named account records the message and proposes from it."""
    company, _ = quiet
    with override_settings(AGENT_INBOX_AGENT_USERNAMES=[READER], AGENT_AUTO_APPLY_USERNAMES=[READER]):
        reader = make_user(READER)
        proposal = update(reader, company, {'website': SITE})
        task = create(reader, 'task', company, {'title': 'Call back'})
    assert (proposal.status, task.status) == ('auto_applied', 'auto_applied'), (proposal.wait_code, task.wait_code)
    assert Task.objects.get(pk=task.applied_record_id).created_by == reader


# ------------------------------------------------------------------ what counts as evidence


def test_without_a_named_recorder_everything_waits(agent, quiet):
    company, _ = quiet
    with override_settings(AGENT_INBOX_TRUSTED_RECORDER_USERNAMES=None):
        assert not policy.trusted_recorder_names()
        assert update(agent, company, {'website': SITE}).wait_code == 'untrusted_evidence'


def test_a_quote_without_a_stored_message_waits(agent, quiet):
    company, _ = quiet
    claimed = {'evidence_quote': QUOTE, 'evidence_source_system': 'gmail',
               'evidence_source_ref': 'msg-claimed@mail.example.com', 'evidence_occurred_at': iso_ago(hours=1)}
    proposal = update(agent, company, {'website': SITE}, given=claimed)
    assert proposal.wait_code == 'untrusted_evidence' and proposal.evidence_verified is False


@pytest.mark.parametrize('by, via', [
    ('theo', 'rest'), ('theo', 'mcp'), ('theo', 'job'),  # the agent's own text
    ('capture-job', 'job'), ('reviewer-person', 'ui'),   # somebody, but nobody on the list
    (READER, 'rest'), (READER, 'mcp'), (READER, 'ui'),   # the reader's account used from outside the server
])
def test_only_the_servers_own_reader_counts(agent, quiet, by, via):
    company, _ = quiet
    proposal = update(agent, company, {'website': SITE}, by=by, via=via)
    assert proposal.evidence_verified is True
    assert (proposal.status, proposal.wait_code) == ('proposed', 'untrusted_evidence')


@pytest.mark.parametrize('system', ['manual', 'crm', 'agent'])
def test_text_a_person_or_an_agent_wrote_is_not_a_source(agent, quiet, system):
    company, _ = quiet
    assert update(agent, company, {'website': SITE}, source_system=system).wait_code == 'untrusted_evidence'


@pytest.mark.parametrize('change', [{'source_ref': ''}, {'body': ''}, {'is_void': True}, {'is_redacted': True}])
def test_the_message_must_be_whole_when_the_change_is_applied(agent, quiet, monkeypatch, change):
    company, _ = quiet
    real = auto_apply.attempt

    def late(proposal):
        Activity.objects.filter(pk=proposal.activity_id).update(**change)
        if 'source_ref' in change:
            ChangeProposal.objects.filter(pk=proposal.pk).update(evidence_source_ref='')
        return real(proposal)
    monkeypatch.setattr(auto_apply, 'attempt', late)
    expected = 'source_redacted' if 'is_redacted' in change else 'untrusted_evidence'
    assert update(agent, company, {'website': SITE}).wait_code == expected


def test_the_date_is_the_messages_own(agent, person, quiet, monkeypatch):
    """The stored date of the proposal is not trusted, even if something else wrote it."""
    company, _ = quiet
    person_edits(person, company, 'website', THIRD_SITE)
    real = auto_apply.attempt

    def claims_later(proposal):
        ChangeProposal.objects.filter(pk=proposal.pk).update(evidence_occurred_at=timezone.now())
        return real(proposal)
    monkeypatch.setattr(auto_apply, 'attempt', claims_later)
    assert update(agent, company, {'website': SITE}).wait_code == 'changed_since_evidence'


def test_the_message_must_belong_to_the_company_when_the_change_is_applied(
        agent, quiet, other_company, monkeypatch):
    company, _ = quiet
    real = auto_apply.attempt

    def late(proposal):
        Activity.objects.filter(pk=proposal.activity_id).update(company=other_company)
        return real(proposal)
    monkeypatch.setattr(auto_apply, 'attempt', late)
    proposal = update(agent, company, {'website': SITE})
    company.refresh_from_db()
    assert proposal.wait_code == 'untrusted_evidence' and company.website == OLD_SITE


# ------------------------------------------------------------------ the new value stands in the quote


def said(company, quote, body=None):
    return {'evidence_quote': quote,
            'activity_id': str(captured(company, body=body or f'Hello, {quote} Regards').pk)}


PHONE, EMAIL, IN = '+66 2 111 2222', 'pat@new.example.com', 'https://linkedin.com/in/pat-example'


@pytest.mark.parametrize('field, value, quote', [
    ('phone', PHONE, 'our number is now +66 2 111 2222.'), ('phone', PHONE, 'call +6621112222, please'),
    ('mobile', '+6621112222', 'mobile: (+66) 2-111.2222'), ('phone', PHONE, 'T: +66 2 111 2222 / +66 2 333 4444'),
    ('email', EMAIL, 'write to Pat@New.Example.com.'), ('email', EMAIL, 'Pat <mailto:pat@new.example.com>'),
    ('email', EMAIL, "(E:pat@new.example.com)"),
    ('name', 'Pat Example-Lee', 'my name is PAT  Example-Lee, as of today'), ('name', 'สมชาย', 'ชื่อ สมชาย ครับ'),
    ('title', 'Director', 'I am now director.'), ('department', 'IT', 'I moved to IT.'),
    ('department', 'R&D', 'I moved to R&D!'),
    ('linkedin_url', IN, 'see LinkedIn.com/in/pat-example/'), ('linkedin_url', IN, f'see {IN}.'),
])
def test_a_value_that_stands_whole_in_the_quote_is_applied(agent, quiet, field, value, quote):
    company, contact = quiet
    proposal = update(agent, emptied(contact), {field: value}, given=said(company, quote))
    assert proposal.status == 'auto_applied', proposal.wait_detail


@pytest.mark.parametrize('field, value, quote', [
    ('phone', PHONE, 'thank you for the call'), ('phone', PHONE, 'our number is 02 111 2222'),
    ('phone', PHONE, 'our number is +66 2 111 22223'), ('phone', '+66 2 111 222', 'our number is +66 2 111 2222'),
    ('phone', PHONE, 'our number is +66 2 111 2222-5'), ('phone', PHONE, 'our number is +66 2 111 2222/3'),
    ('phone', PHONE, 'our number is +66 2 111 2222 ext. 5'), ('phone', PHONE, 'our number is +66 2 111 2222x5'),
    ('phone', PHONE, 'our number is 66 2 111 2222'),
    ('phone', PHONE, 'part no. A+66 2 111 2222'),
    ('email', EMAIL, 'write to sam.pat@new.example.com'), ('email', EMAIL, 'write to pat@new.example.com.au'),
    ('email', EMAIL, "write to o'pat@new.example.com"), ('email', EMAIL, 'write to sam+pat@new.example.com'),
    ('name', 'Ann', 'I am Anna'), ('name', 'Ann', 'I am Ann-Marie'), ('name', 'Pat', 'write to pat@new.example.com'),
    ('name', 'สมชา', 'ชื่อ สมชาย ครับ'), ('name', 'กาน', 'ชื่อ กาน\u0e34 ครับ'),
    ('title', 'Director', 'ask the directorate'), ('department', 'IT', 'is it open'), ('title', '-', 'yes - today'),
    *(('linkedin_url', IN, f'see {link}') for link in (
        'linkedin.com/in/pat-example-2', 'linkedin.com/in/pat-example/x', 'linkedin.com/in/pat-example,b',
        'www.linkedin.com/in/pat-example', 'http://linkedin.com/in/pat-example')),
])
def test_a_value_that_is_missing_partial_or_unclear_waits_and_a_person_can_accept(
        agent, person, quiet, field, value, quote):
    company, contact = quiet
    proposal = update(agent, emptied(contact), {field: value}, given=said(company, quote))
    contact.refresh_from_db()
    assert (proposal.status, proposal.wait_code) == ('proposed', 'not_in_quote')
    assert getattr(contact, field) != value
    assert decide(session_client(person), proposal.pk, 'accept').status_code == 200


@pytest.mark.parametrize('field, value, quote, body', [
    ('phone', PHONE, 'call +66 2 111 2222', 'Please call +66 2 111 22223 today'),
    ('phone', '+66 2 111 222', '+66 2 111 222', 'Please call +66 2 111 2222 today'),
    ('email', EMAIL, 'pat@new.example.com', 'Write to sam.pat@new.example.com today'),
    ('name', 'Ann', 'I am Ann', 'Hello, I am Anna'),
    ('linkedin_url', IN, IN, f'See {IN}-2 today'),
    ('title', 'Director', 'I left', 'I left. Sam is Director now'),  # in the message, but not in the quote
])
def test_a_quote_cannot_cut_a_longer_value_short(agent, quiet, field, value, quote, body):
    company, contact = quiet
    proposal = update(agent, emptied(contact), {field: value}, given=said(company, quote, body))
    assert proposal.wait_code == 'not_in_quote'


def test_every_value_must_be_quoted_and_the_card_names_the_missing_ones(agent, quiet):
    company, contact = quiet
    proposal = update(agent, contact, {'title': 'Director', 'department': 'Operations'},
                      given=said(company, 'I am Director now.'))
    contact.refresh_from_db()
    assert proposal.wait_code == 'not_in_quote' and contact.title == 'Manager'
    assert 'department' in proposal.wait_detail and 'title' not in proposal.wait_detail
    assert update(agent, company, {'website': SITE}, given=said(company, 'new site: new.example.com/.')
                  ).status == 'auto_applied'
    assert update(agent, company, {'website': OTHER_SITE}, given=said(company, 'info@other.example.com')
                  ).wait_code == 'not_in_quote'


@pytest.mark.parametrize('patch, quote, code', [
    ({'name': 'Sam Example', 'email': 'sam@riverside.example.com', 'preferred_contact_method': 'Phone'},
     'Sam Example (sam@riverside.example.com) takes over.', ''),
    ({'name': 'Sam Example', 'email': 'sam@riverside.example.com', 'phone': PHONE},
     'Sam Example (sam@riverside.example.com) takes over.', 'not_in_quote'),
    ({'name': 'Sam Example', 'email': 'sam@riverside.example.com'}, 'Sam takes over.', 'not_in_quote'),
])
def test_a_new_contact_is_held_to_the_same(agent, quiet, patch, quote, code):
    company, _ = quiet
    assert create(agent, 'new_contact', company, patch, given=said(company, quote)).wait_code == code


def test_what_is_seldom_said_word_for_word_is_applied_with_its_quote_kept(agent, person, quiet, deal):
    company, contact = quiet
    quote = 'Please ring me, and the offer looks good; back in February.'
    for record, patch in ((contact, {'preferred_contact_method': 'Phone'}),
                          (deal, {'stage': 'Quotation Sent', 'follow_up_date': '2027-02-01'})):
        proposal = update(agent, record, patch, given=said(company, quote))
        assert proposal.status == 'auto_applied', proposal.wait_detail
        shown = session_client(person).get(f'{PROPOSALS}{proposal.pk}/').json()
        assert shown['evidence_quote'] == quote and shown['evidence_verified'] is True


def test_which_values_must_be_quoted():
    exempt = {'preferred_contact_method', 'notes'}
    assert policy.QUOTED_FIELDS == {'website'} | set(CONTACT_FIELDS) - exempt
    assert set(policy.CHANGE_CLASSES['new_contact']['contact']) - policy.QUOTED_FIELDS == exempt


# ------------------------------------------------------------------ who said it, and whose value it is


@pytest.mark.parametrize('direction', ['outbound', 'internal'])
def test_a_value_must_come_from_an_inbound_message(agent, quiet, deal, direction):
    company, contact = quiet
    for record, patch in ((contact, {'title': 'Director'}), (company, {'website': SITE})):
        assert update(agent, record, patch, direction=direction).wait_code == 'not_inbound'
    assert create(agent, 'new_contact', company, {'name': 'Sam Example', 'email': 'sam@riverside.example.com'},
                  direction=direction).wait_code == 'not_inbound'
    for proposal in (update(agent, deal, {'stage': 'Quotation Sent', 'follow_up_date': '2027-02-01'},
                            direction=direction),
                     update(agent, company, {'notes': 'Offer sent'}, kind='note', direction=direction),
                     create(agent, 'task', company, {'title': 'Call back'}, direction=direction)):
        assert proposal.status == 'auto_applied', proposal.wait_detail


@pytest.mark.parametrize('field, value, ours', [
    ('email', 'sales@ours.example.com', True), ('email', 'sales@mail.Ours.example.com', True),
    ('email', 'our.desk@freemail.example.com', True), ('email', 'other@freemail.example.com', False),
    ('email', 'sales@notours.example.com', False), ('linkedin_url', 'https://ours.example.com/in/pat', True),
    ('phone', '+66 2 999 0000', True), ('mobile', '02 999 0000', True), ('phone', '+66 2 999 0001', False),
])
def test_our_own_details_are_never_a_clients(agent, quiet, field, value, ours):
    _, contact = quiet
    proposal = update(agent, emptied(contact), {field: value})
    assert proposal.wait_code == ('own_value' if ours else ''), proposal.wait_detail


@pytest.mark.parametrize('link, waits', [
    ('https://www.linkedin.com/company/example-music', True), ('https://linkedin.com/school/example', True),
    ('https://linkedin.com.example.com/in/pat', True), ('https://th.linkedin.com/in/pat-example', False),
])
def test_a_linkedin_page_that_is_not_a_persons_waits(agent, quiet, link, waits):
    """Our signature links to our own company page."""
    proposal = update(agent, quiet[1], {'linkedin_url': link})
    assert proposal.wait_code == ('own_details_unknown' if waits else ''), proposal.wait_detail


def test_our_own_website_is_never_a_clients(agent, quiet):
    company, _ = quiet
    for site in ('https://ours.example.com', 'https://www.ours.example.com:443/about?x=1'):
        assert update(agent, company, {'website': site}).wait_code == 'own_value'


@pytest.mark.parametrize('setting, waiting_field, value', [
    ('CAPTURE_INTERNAL_DOMAINS', 'email', 'pat.new@riverside.example.com'),
    ('AGENT_INBOX_OWN_PHONE_NUMBERS', 'phone', '+66 2 111 2222'),
])
def test_while_our_own_details_are_not_known_such_a_value_waits(agent, quiet, setting, waiting_field, value):
    _, contact = quiet
    with override_settings(**{setting: []}):
        assert update(agent, emptied(contact), {waiting_field: value}).wait_code == 'own_details_unknown'
        assert update(agent, contact, {'title': 'Director'}).status == 'auto_applied'


@pytest.mark.parametrize('said_as, waits', [
    ('https://linkedin.com/in/Pat-Example', False), ('LinkedIn.com/in/Pat-Example', False),
    ('https://linkedin.com/in/pat-example', True), ('https://linkedin.com/IN/Pat-Example', True),
])
def test_the_path_of_a_link_is_compared_with_its_case(agent, quiet, said_as, waits):
    company, contact = quiet
    proposal = update(agent, contact, {'linkedin_url': 'https://linkedin.com/in/Pat-Example'},
                      given=said(company, f'see {said_as} please'))
    assert proposal.wait_code == ('not_in_quote' if waits else '')


def test_a_reader_with_an_api_token_is_not_trusted(agent, quiet, monkeypatch):
    company, contact = quiet
    real = auto_apply.attempt

    def gets_a_token(proposal):
        token_client(make_user(READER))
        return real(proposal)
    monkeypatch.setattr(auto_apply, 'attempt', gets_a_token)
    proposal = update(agent, company, {'website': SITE})
    assert proposal.wait_code == 'recorder_has_token' and 'API token' in proposal.wait_detail
    # From then on it is an agent account like any other, and nobody else can cite what it stored...
    with pytest.raises(ServiceError):
        update(agent, contact, {'title': 'Director'})
    # ...while its own suggestions wait.
    with override_settings(AGENT_AUTO_APPLY_USERNAMES=[READER], AGENT_INBOX_AGENT_USERNAMES=[READER]):
        assert update(make_user(READER), contact, {'title': 'Director'}).wait_code == 'recorder_has_token'


# ------------------------------------------------------------------ records made on the website


@pytest.fixture
def made_on_website(person):
    """A company, contact and deal created through the REST API, just now, as the website does."""
    client = session_client(person)

    def post(path, body):
        answer = client.post(f'/api/v1/{path}/', body, format='json')
        assert answer.status_code == 201, answer.json()
        return answer.json()['id']
    company = Company.objects.get(pk=post('companies', {
        'name': 'Web Made', 'country': 'Thailand', 'website': OLD_SITE, 'billing_entity': 'BMAsia Limited'}))
    contact = Contact.objects.get(pk=post('contacts', {
        'company': str(company.pk), 'name': 'Kim Example', 'email': 'kim@riverside.example.com', 'title': 'Manager',
        'contact_type': 'Technical'}))
    Contact.objects.filter(pk=contact.pk).update(**dict.fromkeys(EMAIL_FLAGS, False))
    contact.refresh_from_db()
    deal = Opportunity.objects.get(pk=post('opportunities', {
        'company': str(company.pk), 'name': 'Web deal', 'stage': 'Contacted'}))
    assert set(AuditLog.objects.filter(action='CREATE', record_id__in=[str(company.pk), str(contact.pk)])
               .values_list('changes', flat=True)) == {None}
    return company, contact, deal


def now(**extra):
    return {'occurred_at': timezone.now().isoformat(), **extra}


def test_a_record_made_on_the_website_can_be_updated(agent, made_on_website):
    company, contact, deal = made_on_website
    for record, patch in ((company, {'website': SITE}), (contact, {'title': 'Director', 'department': 'IT'}),
                          (deal, {'stage': 'Quotation Sent', 'follow_up_date': '2027-02-01'})):
        proposal = update(agent, record, patch, **now())
        assert proposal.status == 'auto_applied', (patch, proposal.wait_detail)


def test_a_website_record_saved_since_waits_unless_the_field_is_empty(agent, made_on_website):
    company, contact, _ = made_on_website
    for record in (company, contact):  # saved ten seconds after it was made
        type(record).objects.filter(pk=record.pk).update(
            created_at=record.created_at - timedelta(seconds=15), updated_at=record.created_at - timedelta(seconds=5))
    assert auto_apply_explains(company, 'website') is False and auto_apply_explains(contact, 'title') is False
    assert update(agent, contact, {'title': 'Director'}, **now()).wait_code == 'unexplained_value'
    assert update(agent, contact, {'department': 'IT'}, **now()).status == 'auto_applied'


def auto_apply_explains(record, field):
    from agent_inbox.proposals import _collection, _plain
    model, serializer_class = _collection(type(record).__name__.lower())
    record = model.objects.get(pk=record.pk)
    try:
        auto_apply._check_explained(model, serializer_class, record, _plain(serializer_class(record).data), [field])
    except auto_apply._Wait:
        return False
    return True


@pytest.mark.parametrize('changes, explained', [(None, False), ({'title': {'old': 'x', 'new': 'Manager'}}, True),
                                                ({'title': {'old': 'x', 'new': 'Chef'}}, False)])
def test_a_later_row_on_a_website_record_decides(made_on_website, changes, explained):
    _, contact, _ = made_on_website
    assert auto_apply_explains(contact, 'title') is True
    AuditLog.objects.create(action='UPDATE', model_name='Contact', record_id=str(contact.pk), changes=changes)
    assert auto_apply_explains(contact, 'title') is explained


def test_an_imported_record_only_gets_its_empty_fields_filled(agent, quiet):
    _, contact = quiet
    AuditLog.objects.filter(record_id=str(contact.pk)).delete()
    assert update(agent, contact, {'title': 'Director'}).wait_code == 'unexplained_value'
    assert update(agent, contact, {'department': 'IT'}).status == 'auto_applied'


# ------------------------------------------------------------------ what is applied, and how it is recorded


def test_a_safe_change_is_applied_and_recorded_as_automatic(agent, quiet):
    company, _ = quiet
    proposal = update(agent, company, {'website': SITE})
    company.refresh_from_db()
    assert proposal.status == 'auto_applied', proposal.wait_code
    assert company.website == SITE
    assert proposal.reviewer is None and proposal.reviewer_username == '' and proposal.reviewed_at is None
    row = AuditLog.objects.get(pk=proposal.applied_audit_id)
    data = row.additional_data
    assert row.user == agent and row.changes['website'] == {'before': OLD_SITE, 'after': SITE}
    assert data['applied_automatically'] is True and data['applied_via'] == 'auto_apply'
    assert data['applied_by_agent'] == 'theo' and data['evidence_source_ref'] == proposal.activity.source_ref
    assert proposal.evidence_quote not in str(data), 'a purged source must not leave its text in the history'
    assert proposal.history[-1]['action'] == 'applied automatically'


CONTACT_FIELDS = {'name': 'Pat Example-Lee', 'email': 'pat.new@riverside.example.com', 'phone': '+66811111111',
                  'mobile': '+66 81 222 2222', 'title': 'Director', 'department': 'Operations',
                  'linkedin_url': 'https://www.linkedin.com/in/pat-example', 'preferred_contact_method': 'Phone'}
COMPANY_CLICK = {
    'phone': '+66 2 111 2222', 'email': 'new@riverside.example.com', 'address_line1': '2 Example Road',
    'address_line2': 'Floor 2', 'city': 'Phuket', 'state': 'Phuket', 'postal_code': '83000', 'country': 'Vietnam',
    'legal_entity_name': 'Example Riverside Co., Ltd.', 'tax_id': '0000000000001',
    'billing_entity': 'BMAsia (Thailand) Co., Ltd.',
}


@pytest.mark.parametrize('field', sorted(CONTACT_FIELDS))
def test_each_detail_of_an_ordinary_contact_is_automatic(agent, quiet, field):
    contact = emptied(quiet[1])
    proposal = update(agent, contact, {field: CONTACT_FIELDS[field]})
    assert proposal.status == 'auto_applied', proposal.wait_detail
    contact.refresh_from_db()
    assert getattr(contact, field) == CONTACT_FIELDS[field]


@pytest.mark.parametrize('field, value, quote', [
    ('phone', '+66 2 111 2222', 'please stop using +66 2 111 2222'),
    ('mobile', '+66 2 111 2222', 'please stop using +66 2 111 2222'),
    ('email', 'old@riverside.example.com', 'old@riverside.example.com does not work any more'),
    ('name', 'Sam', 'Dear Sam, thank you'),
])
def test_replacing_who_a_contact_is_waits_for_a_click(agent, person, quiet, field, value, quote):
    """The quote is real and says the value, and still means the opposite."""
    company, contact = quiet
    Contact.objects.filter(pk=contact.pk, mobile='').update(mobile='+66 81 555 5555')
    contact.refresh_from_db()
    was = getattr(contact, field)
    proposal = update(agent, contact, {field: value}, given=said(company, quote))
    contact.refresh_from_db()
    assert (proposal.wait_code, getattr(contact, field)) == ('needs_click', was)
    assert len(proposal.click_reasons) == 1 and proposal.click_reasons[0].startswith('replacing the ')
    assert decide(session_client(person), proposal.pk, 'accept').status_code == 200


def test_every_field_is_covered_here():
    updates = policy.CHANGE_CLASSES['field_update']
    automatic = {c: {f for f, name in fields.items() if name == policy.AUTOMATIC} for c, fields in updates.items()}
    assert automatic == {'company': {'website'}, 'contact': set(CONTACT_FIELDS),
                         'opportunity': {'stage', 'follow_up_date'}}
    assert set(updates['company']) - automatic['company'] == set(COMPANY_CLICK)


def test_a_note_is_added_and_earlier_notes_stay(agent, quiet):
    company, _ = quiet
    proposal = update(agent, company, {'notes': 'Closed on Mondays'}, kind='note')
    company.refresh_from_db()
    assert proposal.status == 'auto_applied' and company.notes == 'Existing company note\n\nClosed on Mondays'


def test_a_new_contact_is_added_inactive_and_receives_no_email(agent, quiet):
    company, _ = quiet
    proposal = create(agent, 'new_contact', company, {'name': 'Sam Example', 'email': 'sam@riverside.example.com'})
    created = Contact.objects.get(pk=proposal.applied_record_id)
    assert proposal.status == 'auto_applied' and created.is_active is False and created.is_primary is False
    assert not any(getattr(created, name) for name in EMAIL_FLAGS)


@pytest.mark.parametrize('stage', ['Quotation Sent', 'Contract Sent'])
def test_a_deal_moves_forward_between_open_stages(agent, deal, stage):
    assert update(agent, deal, {'stage': stage, 'follow_up_date': '2027-02-01'}).status == 'auto_applied'
    deal.refresh_from_db()
    assert deal.stage == stage and str(deal.follow_up_date) == '2027-02-01'


# ------------------------------------------------------------------ what waits for a click


@pytest.mark.parametrize('patch', [*({key: value} for key, value in COMPANY_CLICK.items()),
                                   {'website': SITE, 'tax_id': '0000000000001'}])
def test_what_prints_on_documents_waits_and_so_does_a_mixed_change(agent, person, quiet, patch):
    company, _ = quiet
    before = {key: getattr(company, key) for key in patch}
    proposal = update(agent, company, patch)
    company.refresh_from_db()
    assert (proposal.status, proposal.wait_code) == ('proposed', 'needs_click')
    assert {key: getattr(company, key) for key in patch} == before
    assert decide(session_client(person), proposal.pk, 'accept').status_code == 200
    company.refresh_from_db()
    assert all(getattr(company, key) == value for key, value in patch.items())


STEERING = [
    *({flag: True} for flag in ('receives_contract_emails', 'receives_quote_emails', 'receives_renewal_emails',
                                'receives_invoice_emails', 'receives_payment_emails')),
    {'is_primary': True}, *({'contact_type': kind} for kind in ('Primary', 'Billing', 'Decision Maker')),
    *({'notification_types': [kind]} for kind in ('contract', 'quote', 'renewal', 'invoice', 'payment',
                                                  'Invoices', 'renewal_reminders')),
    {'notification_types': 'invoice'},  # not a list: unreadable, so careful
]


@pytest.mark.parametrize('flags', STEERING, ids=str)
def test_who_a_document_goes_to_is_changed_by_a_click(agent, quiet, flags):
    _, contact = quiet
    Contact.objects.filter(pk=contact.pk).update(**flags)
    contact.refresh_from_db()
    for field in ('name', 'email', 'phone', 'mobile'):
        answer = policy.classify('field_update', 'contact', {field: CONTACT_FIELDS[field]}, contact)
        assert answer.name == policy.CLICK and len(answer.click) == 1, field
    proposal = update(agent, contact, {'email': CONTACT_FIELDS['email'], 'title': 'Director'})
    contact.refresh_from_db()
    assert proposal.wait_code == 'needs_click' and contact.title == 'Manager'
    assert update(agent, contact, {'department': 'Operations'}).status == 'auto_applied'


@pytest.mark.parametrize('kind', ['Technical', 'Other'])
def test_a_contact_who_only_gets_other_emails_is_ordinary(quiet, kind):
    _, contact = quiet
    contact.contact_type, contact.receives_seasonal_emails = kind, True
    contact.notification_types = ['seasonal', 'zone_alerts']
    contact.email = ''
    assert policy.classify('field_update', 'contact', {'email': 'x@example.com'}, contact).name == policy.AUTOMATIC


@pytest.mark.parametrize('status, waits', [('active', True), ('paused', True), ('completed', False)])
@pytest.mark.parametrize('prospect', [True, False])
def test_the_email_of_someone_in_a_sequence_waits(agent, quiet, deal, prospect, status, waits):
    company, contact = quiet
    if prospect:
        sequence = ProspectSequence.objects.create(name='Example', trigger_type='new_opportunity')
        ProspectEnrollment.objects.create(sequence=sequence, opportunity=deal, contact=contact, status=status)
    else:
        sequence = EmailSequence.objects.create(name='Example', created_by=agent)
        SequenceEnrollment.objects.create(sequence=sequence, contact=contact, company=company, status=status)
    emptied(contact)
    assert update(agent, contact, {'phone': CONTACT_FIELDS['phone']}).status == 'auto_applied'
    proposal = update(agent, contact, {'email': CONTACT_FIELDS['email']})
    assert proposal.wait_code == ('needs_click' if waits else '')
    assert ('sequence' in proposal.wait_detail) is waits


def test_emptying_a_filled_field_waits_and_filling_an_empty_one_does_not(agent, quiet, deal):
    company, contact = quiet
    proposal = update(agent, company, {'website': ''})
    company.refresh_from_db()
    assert proposal.wait_code == 'needs_click' and company.website == OLD_SITE
    assert 'emptying' in proposal.wait_detail
    assert update(agent, contact, {'department': 'Operations'}).status == 'auto_applied'
    Opportunity.objects.filter(pk=deal.pk).update(follow_up_date='2027-01-05')
    assert update(agent, deal, {'follow_up_date': None}).wait_code == 'needs_click'


CLOSING = [
    {'stage': 'Won', 'actual_close_date': '2026-12-20'},
    {'stage': 'Lost', 'actual_close_date': '2026-12-20', 'lost_reason': 'price'},
    {'expected_value': '1200.00'}, {'currency': 'USD'}, {'stage': 'Quotation Sent', 'expected_value': '1200.00'},
]


@pytest.mark.parametrize('patch', CLOSING)
def test_money_and_closing_a_deal_wait_and_a_click_applies_them(agent, person, deal, patch):
    proposal = update(agent, deal, patch)
    deal.refresh_from_db()
    assert proposal.wait_code == 'needs_click' and deal.stage == 'Contacted' and deal.expected_value is None
    assert decide(session_client(person), proposal.pk, 'accept').status_code == 200
    deal.refresh_from_db()
    assert all(str(getattr(deal, key)) == value for key, value in patch.items())


@pytest.mark.parametrize('now, wanted', [('Quotation Sent', 'Contacted'), ('Contract Sent', 'Contacted'),
                                         ('Contract Sent', 'Quotation Sent')])
def test_moving_a_deal_back_waits(agent, deal, now, wanted):
    Opportunity.objects.filter(pk=deal.pk).update(stage=now)
    proposal = update(agent, deal, {'stage': wanted})
    assert proposal.wait_code == 'needs_click' and 'back' in proposal.wait_detail


@pytest.mark.parametrize('closed', ['Won', 'Lost'])
def test_reopening_waits_and_clears_the_closing_date(agent, person, deal, closed):
    Opportunity.objects.filter(pk=deal.pk).update(stage=closed, actual_close_date='2026-11-01')
    proposal = update(agent, deal, {'stage': 'Contacted'})
    assert proposal.wait_code == 'needs_click'
    assert proposal.patch == {'stage': 'Contacted', 'actual_close_date': None}, 'the reviewer sees the date go'
    assert decide(session_client(person), proposal.pk, 'accept').status_code == 200
    deal.refresh_from_db()
    assert (deal.stage, deal.actual_close_date) == ('Contacted', None)


def test_reopening_cannot_keep_or_set_a_closing_date(agent, person, deal):
    Opportunity.objects.filter(pk=deal.pk).update(stage='Won', actual_close_date='2026-11-01')
    with pytest.raises(ServiceError) as caught:
        update(agent, deal, {'stage': 'Contacted', 'actual_close_date': '2026-11-01'})
    assert caught.value.code == 'invalid_value'
    proposal = update(agent, deal, {'stage': 'Contacted'})
    answer = decide(session_client(person), proposal.pk, 'accept-with-edits', drop_fields=['actual_close_date'])
    assert answer.status_code == 422
    deal.refresh_from_db()
    assert deal.stage == 'Won'


@pytest.mark.parametrize('stage', ['Contacted', 'Won'])
def test_every_close_needs_its_own_date(agent, person, deal, stage):
    """A date left over from an earlier close is not the day of this one, unless the source says so."""
    Opportunity.objects.filter(pk=deal.pk).update(stage=stage, actual_close_date='2026-11-01')
    with pytest.raises(ServiceError) as caught:
        update(agent, deal, {'stage': 'Lost'})
    assert caught.value.code == 'close_date_required'
    proposal = update(agent, deal, {'stage': 'Lost', 'actual_close_date': '2026-11-01'})
    assert proposal.patch['actual_close_date'] == '2026-11-01', 'kept, although the record already has it'
    client = session_client(person)
    assert decide(client, proposal.pk, 'accept-with-edits', drop_fields=['actual_close_date']).status_code == 422
    assert decide(client, proposal.pk, 'accept').status_code == 200


@pytest.mark.parametrize('stage, stored, patch, code', [
    ('Contacted', None, {'actual_close_date': '2026-12-20'}, 'invalid_value'),
    ('Contacted', None, {'stage': 'Quotation Sent', 'actual_close_date': '2026-12-20'}, 'invalid_value'),
    ('Won', '2026-11-01', {'actual_close_date': None}, 'close_date_required'),
    ('Won', '2026-11-01', {'actual_close_date': '2026-11-02'}, None),
])
def test_a_deal_ends_up_closed_with_a_date_or_open_without_one(agent, person, deal, stage, stored, patch, code):
    Opportunity.objects.filter(pk=deal.pk).update(stage=stage, actual_close_date=stored)
    if code:
        with pytest.raises(ServiceError) as caught:
            update(agent, deal, patch)
        assert caught.value.code == code
        return
    assert decide(session_client(person), update(agent, deal, patch).pk, 'accept').status_code == 200


def test_the_deal_is_checked_again_as_it_would_be_after_the_edits(agent, person, deal):
    client = session_client(person)
    closing = update(agent, deal, {'stage': 'Won', 'actual_close_date': '2026-12-20'})
    for body in ({'drop_fields': ['stage']}, {'drop_fields': ['actual_close_date']},
                 {'edits': {'stage': 'Contract Sent'}}, {'edits': {'actual_close_date': None}}):
        assert decide(client, closing.pk, 'accept-with-edits', **body).status_code == 422, body
        deal.refresh_from_db()
        assert (deal.stage, deal.actual_close_date) == ('Contacted', None)
        closing.refresh_from_db()
    assert decide(client, closing.pk, 'accept-with-edits', edits={'actual_close_date': '2026-12-21'}
                  ).status_code == 200


def test_a_plain_accept_checks_the_deal_as_it_is_by_then(agent, person, deal):
    Opportunity.objects.filter(pk=deal.pk).update(stage='Won', actual_close_date='2026-11-01')
    waits = update(agent, deal, {'actual_close_date': '2026-12-20'})
    Opportunity.objects.filter(pk=deal.pk).update(stage='Contacted')
    answer = decide(session_client(person), waits.pk, 'accept')
    assert answer.status_code == 422 and 'is open' in str(answer.json())


def test_dropping_the_stage_drops_the_clearing_that_came_with_it(agent, person, deal):
    Opportunity.objects.filter(pk=deal.pk).update(stage='Won', actual_close_date='2026-11-01')
    client = session_client(person)
    both = update(agent, deal, {'stage': 'Contacted', 'follow_up_date': '2027-02-01'})
    assert both.patch['actual_close_date'] is None
    assert decide(client, both.pk, 'accept-with-edits', drop_fields=['stage']).status_code == 200
    deal.refresh_from_db()
    assert (deal.stage, str(deal.actual_close_date), str(deal.follow_up_date)) == ('Won', '2026-11-01', '2027-02-01')
    only = update(agent, deal, {'stage': 'Quotation Sent'})
    assert decide(client, only.pk, 'accept-with-edits', drop_fields=['stage']).status_code == 400, 'nothing is left'


def test_a_date_left_on_an_open_deal_is_cleared_with_its_next_stage(agent, person, deal):
    """Reopening a deal on the website leaves the date behind."""
    Opportunity.objects.filter(pk=deal.pk).update(actual_close_date='2026-11-01')
    assert update(agent, deal, {'follow_up_date': '2027-02-01'}).status == 'auto_applied', 'not about the stage'
    proposal = update(agent, deal, {'stage': 'Quotation Sent'})
    assert proposal.wait_code == 'needs_click' and proposal.patch['actual_close_date'] is None
    assert decide(session_client(person), proposal.pk, 'accept').status_code == 200
    deal.refresh_from_db()
    assert (deal.stage, deal.actual_close_date) == ('Quotation Sent', None)


def test_a_duplicate_is_never_marked(agent, deal):
    with pytest.raises(ServiceError) as caught:
        update(agent, deal, {'stage': 'Lost', 'actual_close_date': '2026-12-20', 'lost_reason': 'duplicate'})
    assert caught.value.code == 'invalid_value'


def test_the_write_path_refuses_money_even_if_the_rules_were_wrong(agent, deal, monkeypatch):
    monkeypatch.setattr(policy, 'classify', lambda *args: policy.ChangeClass(policy.AUTOMATIC))
    for patch in ({'expected_value': '9.00'}, {'stage': 'Won', 'actual_close_date': '2026-12-20'}):
        proposal = update(agent, deal, patch)
        assert (proposal.status, proposal.wait_code) == ('proposed', 'apply_refused')
    deal.refresh_from_db()
    assert deal.stage == 'Contacted' and deal.expected_value is None


# ------------------------------------------------------------------ the rules are read again at accept


def test_a_reviewer_is_told_when_a_change_has_come_to_need_more_care(agent, person, quiet):
    contact = emptied(quiet[1])
    proposal = waiting(agent, contact, {'phone': CONTACT_FIELDS['phone']})
    assert proposal.click_reasons == []
    Contact.objects.filter(pk=contact.pk).update(is_primary=True)
    client, seen = session_client(person), seen_version(proposal)
    answer = decide(client, proposal.pk, 'accept', seen_version=seen)
    assert answer.status_code == 409 and answer.json()['code'] == 'click_reasons_changed'
    fresh = answer.json()['proposal']
    assert 'phone number of a contact' in fresh['wait_detail'] and fresh['seen_version'] != seen
    contact.refresh_from_db()
    assert contact.phone == ''
    assert decide(client, proposal.pk, 'accept', seen_version=seen).json()['code'] == 'stale_view'
    assert decide(client, proposal.pk, 'accept', seen_version=fresh['seen_version']).status_code == 200


def test_reasons_that_are_the_same_or_gone_are_handled(agent, person, quiet):
    company, contact = quiet
    emptied(contact)
    client = session_client(person)
    same = update(agent, company, {'tax_id': '0000000000001'})
    assert same.click_reasons == ['the tax ID']
    assert decide(client, same.pk, 'accept').status_code == 200
    Contact.objects.filter(pk=contact.pk).update(is_primary=True)
    contact.refresh_from_db()
    gone = update(agent, contact, {'phone': CONTACT_FIELDS['phone']})
    Contact.objects.filter(pk=contact.pk).update(is_primary=False)
    assert decide(client, gone.pk, 'accept').json()['code'] == 'click_reasons_changed'
    gone.refresh_from_db()
    assert (gone.click_reasons, gone.wait_code, gone.wait_detail) == ([], '', '')
    assert decide(client, gone.pk, 'accept').status_code == 200


def test_a_suggestion_from_before_reasons_were_kept_is_shown_with_them_first(agent, person, quiet):
    company, contact = quiet
    old_plain = waiting(agent, contact, {'title': 'Director'})
    old_careful = waiting(agent, company, {'phone': COMPANY_CLICK['phone']})
    ChangeProposal.objects.update(click_reasons=None, wait_code='', wait_detail='')
    client = session_client(person)
    assert decide(client, old_plain.pk, 'accept').status_code == 200
    assert decide(client, old_careful.pk, 'accept').json()['code'] == 'click_reasons_changed'
    assert decide(client, old_careful.pk, 'accept').status_code == 200


# ------------------------------------------------------------------ evidence date, newer changes, rivals


def person_edits(person, record, field, value):
    before = getattr(record, field)
    setattr(record, field, value)
    record.save()
    AuditLog.objects.create(user=person, action='UPDATE', model_name=type(record).__name__,
                            record_id=str(record.pk), changes={field: {'old': before, 'new': value}})


def test_a_value_a_person_changed_after_the_source_said_it_waits(agent, person, quiet):
    _, contact = quiet
    person_edits(person, contact, 'department', 'Kitchen')
    proposal = update(agent, contact, {'department': 'Operations'})
    contact.refresh_from_db()
    assert proposal.wait_code == 'changed_since_evidence' and contact.department == 'Kitchen'
    assert update(agent, contact, {'title': 'Director'}).status == 'auto_applied', 'another field is not affected'


def test_a_save_without_history_after_the_source_waits(agent, quiet):
    company, _ = quiet
    company.save()
    assert update(agent, company, {'website': SITE}).wait_code == 'changed_since_evidence'


def test_a_value_the_history_does_not_explain_waits(agent, person, quiet):
    """A bulk write leaves neither a history row nor a new updated_at."""
    company, contact = quiet
    type(company).objects.filter(pk=company.pk).update(website=THIRD_SITE)
    company.refresh_from_db()
    assert update(agent, company, {'website': SITE}).wait_code == 'unexplained_value'
    AuditLog.objects.filter(record_id=str(contact.pk)).delete()
    assert update(agent, contact, {'title': 'Director'}).wait_code == 'unexplained_value', 'no history at all'


@pytest.mark.parametrize('changes, explained', [
    ({'title': {'old': '', 'new': 'Manager'}}, True), ({'title': {'before': '', 'after': 'Manager'}}, True),
    ({'title': {'old': '', 'new': 'Chef'}}, False), ({'title': {'old': None, 'new': '[hidden]'}}, False),
    ({'title': 'Manager'}, False), (None, False), ({'phone': {'old': '', 'new': '1'}}, True),
])
def test_the_latest_row_that_may_concern_the_field_decides(agent, quiet, changes, explained):
    _, contact = quiet
    row = AuditLog.objects.create(action='UPDATE', model_name='Contact', record_id=str(contact.pk), changes=changes)
    AuditLog.objects.filter(pk=row.pk).update(timestamp=timezone.now() - timedelta(days=5))
    proposal = update(agent, contact, {'title': 'Director'})
    assert proposal.wait_code == ('' if explained else 'unexplained_value')


def test_a_record_created_without_the_field_explains_that_it_is_empty(agent, company):
    contact = Contact.objects.create(company=company, name='Kim Example', email='kim@riverside.example.com',
                                     department='Kitchen', **dict.fromkeys(EMAIL_FLAGS, False))
    settle(contact)
    row = AuditLog.objects.get(record_id=str(contact.pk))
    AuditLog.objects.filter(pk=row.pk).update(changes={'name': row.changes['name']})
    assert update(agent, contact, {'title': 'Director'}).status == 'auto_applied'
    assert update(agent, contact, {'department': 'Operations'}).wait_code == 'unexplained_value'


def test_an_older_source_never_replaces_a_newer_one(agent, other_agent, quiet):
    company, _ = quiet
    assert update(agent, company, {'website': SITE}, occurred_at=iso_ago(hours=1)).status == 'auto_applied'
    late = update(other_agent, company, {'website': OTHER_SITE}, occurred_at=iso_ago(hours=5))
    assert late.wait_code == 'changed_since_evidence'
    late.delete()
    newer = update(other_agent, company, {'website': THIRD_SITE}, occurred_at=iso_ago(minutes=30))
    assert newer.status == 'auto_applied', newer.wait_code


def test_another_open_suggestion_for_the_same_field_makes_it_wait(agent, other_agent, quiet):
    company, _ = quiet
    waiting(agent, company, {'website': SITE})
    assert update(other_agent, company, {'website': OTHER_SITE}).wait_code == 'conflict'


def test_another_open_suggestion_that_says_the_same_is_no_conflict(agent, other_agent, person, quiet):
    _, contact = quiet
    both = waiting(agent, contact, {'title': 'Director', 'department': 'Operations'})
    assert update(other_agent, contact, {'title': 'Director'}).status == 'auto_applied'
    assert auto_apply.attempt(both).status == 'proposed', 'the rest of it is still to be decided'
    assert both.wait_code == 'changed_since_evidence'


def test_an_inactive_target_and_a_known_contact_wait(agent, quiet):
    company, contact = quiet
    assert create(agent, 'new_contact', company,
                  {'name': contact.name, 'email': 'x@riverside.example.com'}).wait_code == 'not_acceptable'
    Contact.objects.filter(pk=contact.pk).update(is_active=False)
    assert update(agent, contact, {'title': 'Director'}).wait_code == 'inactive'


def test_a_record_that_changes_between_storing_and_applying_waits(agent, quiet, monkeypatch):
    """The other writer commits after the snapshot was taken and before the locks are."""
    company, _ = quiet
    real = auto_apply.attempt

    def late(proposal):
        type(company).objects.filter(pk=company.pk).update(website=THIRD_SITE)
        AuditLog.objects.filter(record_id=str(company.pk)).update(
            changes={'website': {'old': None, 'new': THIRD_SITE}})
        return real(proposal)
    monkeypatch.setattr(auto_apply, 'attempt', late)
    proposal = update(agent, company, {'website': SITE})
    company.refresh_from_db()
    assert proposal.wait_code == 'record_changed' and company.website == THIRD_SITE


def test_an_unexpected_error_leaves_it_waiting_and_the_record_alone(agent, quiet, monkeypatch):
    company, _ = quiet
    monkeypatch.setattr(auto_apply, '_undo_data', lambda *args: 1 / 0)
    proposal = update(agent, company, {'website': SITE})
    company.refresh_from_db()
    assert (proposal.status, proposal.wait_code) == ('proposed', 'apply_error')
    assert company.website == OLD_SITE
    assert not AuditLog.objects.filter(record_id=str(company.pk), action='UPDATE').exists()


def test_the_daily_cap_makes_the_next_one_wait_per_agent(agent, other_agent, quiet):
    company, contact = quiet
    with override_settings(AGENT_AUTO_APPLY_DAILY_CAP='1'):
        assert update(agent, company, {'website': SITE}).status == 'auto_applied'
        assert update(agent, contact, {'department': 'Operations'}).wait_code == 'daily_cap'
        assert update(other_agent, contact, {'title': 'Director'}).status == 'auto_applied'


@pytest.mark.parametrize('value, cap', [('0', 0), (0, 0), ('25', 25), ('many', 100), (True, 100), (-3, 100)])
def test_the_cap_setting(value, cap):
    with override_settings(AGENT_AUTO_APPLY_DAILY_CAP=value):
        assert policy.auto_apply_daily_cap() == cap


# ------------------------------------------------------------------ repeats, and a person's no


def test_a_retry_returns_the_first_one(agent, quiet):
    company, contact = quiet
    task = {'kind': 'task', 'company_id': str(company.pk), 'patch': {'title': 'Call back'}, **evidence(company)}
    fields = {'kind': 'field_update', 'target_collection': 'contact', 'target_id': str(contact.pk),
              'patch': {'title': 'Director', 'name': contact.name}, **evidence(company, {'title': 'Director'})}
    for body in (task, fields):
        first, _ = create_proposal(agent, dict(body), via='job')
        assert first.status == 'auto_applied', first.wait_code
        again, replayed = create_proposal(agent, dict(body), via='job')
        assert replayed and again.pk == first.pk
    assert Task.objects.count() == 1


def test_values_the_record_already_has_are_left_out(agent, quiet):
    _, contact = quiet
    proposal = update(agent, contact, {'title': 'Director', 'name': contact.name})
    assert proposal.patch == {'title': 'Director'} and set(proposal.current_values) == {'title'}


def test_a_deal_may_go_back_and_move_on_again_on_a_newer_source(agent, deal):
    first = update(agent, deal, {'stage': 'Quotation Sent'})
    assert first.status == 'auto_applied'
    long_ago = timezone.now() - timedelta(days=30)
    ChangeProposal.objects.filter(pk=first.pk).update(auto_applied_at=long_ago)
    Opportunity.objects.filter(pk=deal.pk).update(stage='Contacted', updated_at=long_ago)
    AuditLog.objects.filter(record_id=str(deal.pk)).update(
        timestamp=long_ago, changes={'stage': {'old': 'Quotation Sent', 'new': 'Contacted'}})
    deal.refresh_from_db()
    claimed = {'evidence_quote': QUOTE, 'evidence_source_system': 'gmail', 'evidence_occurred_at': iso_ago(hours=1)}
    with pytest.raises(ServiceError) as caught:
        update(agent, deal, {'stage': 'Quotation Sent'}, given=claimed)
    assert caught.value.code == 'already_applied', 'a date the agent only claims does not count'
    assert update(agent, deal, {'stage': 'Quotation Sent'}).status == 'auto_applied'


def test_a_rejected_value_is_not_brought_back_with_an_unchanged_one(agent, person, quiet):
    _, contact = quiet
    reject_it(person, waiting(agent, contact, {'mobile': '+66 81 222 2222'}))
    with pytest.raises(ServiceError) as caught:
        update(agent, contact, {'mobile': '+66 81 222 2222', 'title': contact.title})
    assert caught.value.code == 'previously_rejected'


@pytest.mark.parametrize('how', ['rejected', 'undone', 'edited away', 'reopened and expired'])
def test_one_refused_value_makes_a_new_mix_wait(agent, other_agent, person, quiet, how):
    _, contact = quiet
    first = {'mobile': '+66 81 222 2222', 'department': 'Operations'}
    if how == 'undone':
        undo(person, update(agent, contact, first))
    else:
        held = waiting(agent, contact, first)
        if how == 'edited away':
            accept(signed_in(person), held.pk, {'drop_fields': ['mobile'], 'seen_version': seen_version(held)},
                   with_edits=True)
        else:
            held = reject_it(person, held)
        if how == 'reopened and expired':
            reopen(signed_in(person), held.pk, {'note': 'Look again', 'seen_version': seen_version(held)})
            ChangeProposal.objects.filter(pk=held.pk).update(status='expired')
    later = {'mobile': '+66-81-222-2222', 'title': 'Director'}  # the same number, written differently
    proposal = update(other_agent, contact, later, occurred_at=iso_ago(seconds=1))
    assert proposal.wait_code == 'refused_before', proposal.wait_detail
    assert update(other_agent, contact, {'linkedin_url': CONTACT_FIELDS['linkedin_url']}).status == 'auto_applied'


@pytest.mark.parametrize('undone', [True, False])
def test_a_refused_number_or_email_does_not_come_back_another_way(agent, person, quiet, other_company, undone):
    company, contact = quiet
    refused = {'phone': '+66 2 111 2222', 'email': 'bad@riverside.example.com'}
    if undone:
        undo(person, update(agent, emptied(contact, 'phone'), {'phone': refused['phone']}))
        reject_it(person, waiting(agent, contact, {'email': refused['email']}))
    else:
        reject_it(person, waiting(agent, contact, refused))
    assert update(agent, contact, {'mobile': '+66 2 111-2222'}, **now()).wait_code == 'refused_before'
    for patch in ({'name': 'Sam Example', 'email': 'Bad@riverside.example.com'},
                  {'name': 'Kim Example', 'email': 'kim@riverside.example.com', 'mobile': '+6621112222'}):
        assert create(agent, 'new_contact', company, patch).wait_code == 'refused_before', patch
    fine = {'name': 'Lee Example', 'email': 'lee@riverside.example.com', 'phone': '+66 2 111 3333'}
    assert create(agent, 'new_contact', company, fine).status == 'auto_applied'
    assert create(agent, 'new_contact', other_company, {'name': 'Sam Example', **refused}).status == 'auto_applied'


def test_a_value_a_person_accepted_in_the_end_is_not_refused(agent, person, quiet):
    _, contact = quiet
    held = reject_it(person, waiting(agent, contact, {'title': 'Director'}))
    held = reopen(signed_in(person), held.pk, {'note': 'Right after all', 'seen_version': seen_version(held)})
    accept(signed_in(person), held.pk, {'seen_version': seen_version(held)})
    assert auto_apply.refused_part(ChangeProposal.objects.get(pk=held.pk)) == {}


def test_a_rejected_note_waits_when_it_is_only_spaced_differently(agent, person, quiet):
    company, _ = quiet
    reject_it(person, waiting(agent, company, {'notes': 'Closed on Mondays'}, kind='note'))
    assert update(agent, company, {'notes': 'closed on  mondays.'}, kind='note').wait_code == 'refused_before'


@pytest.mark.parametrize('kind, first, again, other', [
    ('task', {'title': 'Call back', 'priority': 'High'}, {'title': 'call  back!', 'priority': 'Low'},
     {'title': 'Send photos'}),
    ('task', {'title': 'Call back', 'description': 'Ask about the lobby'},
     {'title': 'Phone them', 'description': 'ask about the lobby.'}, {'title': 'Send photos'}),
    ('new_contact', {'name': 'Sam Example', 'email': 'sam@riverside.example.com'},
     {'name': 'sam  example', 'email': 'sam.example@riverside.example.com'},
     {'name': 'Lee Example', 'email': 'lee@riverside.example.com'}),
    ('new_contact', {'name': 'Sam Example', 'email': 'sam@riverside.example.com', 'phone': '+66811111111'},
     {'name': 'Reception', 'email': 'desk@riverside.example.com', 'mobile': '+66 81 111 1111'},
     {'name': 'Lee Example', 'email': 'lee@riverside.example.com'}),
])
@pytest.mark.parametrize('undone', [True, False])
def test_refused_new_records_are_recognised_by_content(agent, person, quiet, other_company, kind, first, again,
                                                       other, undone):
    company, _ = quiet
    with override_settings(AGENT_AUTO_APPLY_ENABLED=undone):
        proposal = create(agent, kind, company, first)
    undo(person, proposal) if undone else reject_it(person, proposal)
    Contact.objects.filter(pk=proposal.applied_record_id or None).delete()  # or the duplicate check answers first
    assert create(agent, kind, company, again).wait_code == 'refused_before'
    assert create(agent, kind, company, other).status == 'auto_applied'
    assert create(agent, kind, other_company, again).status == 'auto_applied', 'per company'


# ------------------------------------------------------------------ no side effects


def test_nothing_is_sent_enrolled_or_billed(agent, quiet, deal, contract, monkeypatch):
    """Active sequences that match every stage, and every enrolment method set to fail if called."""
    from crm_app.services import auto_enrollment_service, prospect_enrollment_service
    for service in (auto_enrollment_service.AutoEnrollmentService,
                    prospect_enrollment_service.ProspectEnrollmentService):
        for name in [n for n in vars(service) if not n.startswith('__')]:
            def refuse(*args, _name=name, **kwargs):
                raise AssertionError(f'{_name} was called by an automatic change')
            monkeypatch.setattr(service, name, staticmethod(refuse))
    for trigger in ('new_opportunity', 'stale_deal', 'quote_sent'):
        ProspectSequence.objects.create(name=trigger, trigger_type=trigger, is_active=True)
    company, contact = quiet
    settle(contract)
    documents = [list(model.objects.order_by('pk').values()) for model in (Contract, Quote, Invoice)]
    applied = [
        update(agent, deal, {'stage': 'Quotation Sent'}), update(agent, deal, {'stage': 'Contract Sent'}),
        update(agent, deal, {'follow_up_date': '2027-02-01'}), update(agent, company, {'website': SITE}),
        update(agent, emptied(contact), dict(CONTACT_FIELDS)),
        create(agent, 'new_contact', company, {'name': 'Sam Example', 'email': 'sam@riverside.example.com'}),
        create(agent, 'task', company, {'title': 'Call back', 'related_contract': str(contract.pk)}),
    ]
    assert [p.status for p in applied] == ['auto_applied'] * len(applied), [p.wait_code for p in applied]
    assert mail.outbox == [] and ProspectEnrollment.objects.count() == 0
    assert [list(model.objects.order_by('pk').values()) for model in (Contract, Quote, Invoice)] == documents


# ------------------------------------------------------------------ undo


@pytest.mark.parametrize('off', ['AGENT_AUTO_APPLY_ENABLED', 'CHANGE_PROPOSALS_ENABLED'])
def test_undo_puts_the_earlier_value_back_and_is_on_record(agent, person, quiet, off):
    company, _ = quiet
    proposal = update(agent, company, {'website': SITE})
    with override_settings(**{off: False}):  # undo works after either stop
        undone = undo(person, proposal)
    company.refresh_from_db()
    assert company.website == OLD_SITE and undone.status == 'undone'
    assert undone.undone_by == person and undone.undo_note == 'Wrong number' and undone.reviewer is None
    row = AuditLog.objects.get(pk=undone.undo_audit_id)
    assert row.user == person and row.additional_data['applied_via'] == 'auto_apply_undo'
    assert [entry['action'] for entry in undone.history] == ['applied automatically', 'undone']
    with pytest.raises(ServiceError) as caught:
        undo(person, undone)
    assert caught.value.code == 'not_undoable'


def test_other_decisions_still_need_the_proposals_switch(agent, person, quiet):
    company, _ = quiet
    held = waiting(agent, company, {'website': SITE})
    with override_settings(CHANGE_PROPOSALS_ENABLED=False), pytest.raises(ServiceError) as caught:
        reject_it(person, held)
    assert caught.value.code == 'not_enabled'


def test_an_agent_does_not_raise_an_undone_change_again(agent, person, quiet):
    company, _ = quiet
    undo(person, update(agent, company, {'website': SITE}))
    with pytest.raises(ServiceError) as caught:
        update(agent, company, {'website': SITE})
    assert caught.value.code == 'previously_undone'


@pytest.mark.parametrize('back_again', [False, True])
def test_undo_is_refused_once_a_person_changed_the_value(agent, person, quiet, back_again):
    company, _ = quiet
    proposal = update(agent, company, {'website': SITE})
    company.refresh_from_db()
    person_edits(person, company, 'website', THIRD_SITE)
    if back_again:
        person_edits(person, company, 'website', SITE)
    with pytest.raises(ServiceError) as caught:
        undo(person, proposal)
    assert caught.value.code == 'record_changed' and 'Nothing was undone' in caught.value.detail
    company.refresh_from_db()
    assert company.website == (SITE if back_again else THIRD_SITE)


def test_only_the_latest_change_to_a_value_can_be_undone_and_the_refusal_says_so(agent, person, quiet):
    company, _ = quiet
    first = update(agent, company, {'website': SITE})
    second = update(agent, company, {'website': OTHER_SITE}, **now())
    assert second.status == 'auto_applied', second.wait_detail
    for _ in range(2):  # with the second change on top, and after that one was undone
        with pytest.raises(ServiceError) as caught:
            undo(person, first)
        assert 'Only the latest change to a value can be undone' in caught.value.detail
        if second.status == 'auto_applied':
            second = undo(person, second)
    company.refresh_from_db()
    assert company.website == SITE


def test_undo_is_not_blocked_by_a_change_to_another_field(agent, person, quiet):
    _, contact = quiet
    first = update(agent, contact, {'title': 'Director'})
    update(agent, contact, {'department': 'Operations'})
    undo(person, first)
    contact.refresh_from_db()
    assert (contact.title, contact.department) == ('Manager', 'Operations')


def test_undoing_a_new_contact_or_task_retires_it_and_deletes_nothing(agent, person, quiet):
    """Something that already uses the contact keeps it: the contact stays, inactive."""
    company, _ = quiet
    contact = create(agent, 'new_contact', company, {'name': 'Sam Example', 'email': 'sam@riverside.example.com'})
    task = create(agent, 'task', company, {'title': 'Call back', 'related_contact': contact.applied_record_id})
    undo(person, contact)
    row = Contact.objects.get(pk=contact.applied_record_id)
    assert row.is_active is False and 'undone by reviewer-person' in row.notes
    assert str(Task.objects.get(pk=task.applied_record_id).related_contact_id) == contact.applied_record_id
    undo(person, task)
    assert Task.objects.get(pk=task.applied_record_id).status == 'Cancelled'


def test_undoing_a_new_record_somebody_worked_on_is_refused(agent, person, quiet):
    company, _ = quiet
    task = create(agent, 'task', company, {'title': 'Call back'})
    Task.objects.get(pk=task.applied_record_id).save()
    with pytest.raises(ServiceError) as caught:
        undo(person, task)
    assert caught.value.code == 'record_changed'


def test_undoing_a_note_needs_the_notes_as_they_were_left(agent, person, quiet):
    company, _ = quiet
    first, second = (update(agent, company, {'notes': text}, kind='note') for text in ('One', 'Two'))
    with pytest.raises(ServiceError):
        undo(person, first)
    undo(person, second)
    company.refresh_from_db()
    assert company.notes == 'Existing company note\n\nOne'


def test_only_a_listed_reviewer_with_the_current_view_may_undo(agent, person, quiet):
    company, _ = quiet
    proposal = update(agent, company, {'website': SITE})
    for user, body, code in ((agent, {}, 'human_review_required'),
                             (make_user('someone-else', role='Admin'), {}, 'not_a_reviewer'),
                             (person, {'seen_version': 'old'}, 'stale_view'), (person, {'note': ''}, 'invalid')):
        with pytest.raises(ServiceError) as caught:
            undo(user, proposal, **body)
        assert caught.value.code == code
    company.refresh_from_db()
    assert company.website == SITE


def test_a_waiting_change_cannot_be_undone(agent, person, quiet):
    company, _ = quiet
    with pytest.raises(ServiceError) as caught:
        undo(person, update(agent, company, {'tax_id': '0000000000001'}))
    assert caught.value.code == 'not_undoable'


def test_the_api_reads_automatic_rows_and_agents_see_only_their_own(agent, other_agent, person, quiet):
    company, _ = quiet
    proposal = update(agent, company, {'website': SITE})
    rows = session_client(person).get(PROPOSALS, {'status': 'auto_applied'}).json()['results']
    assert [row['id'] for row in rows] == [str(proposal.pk)] and rows[0]['status'] == 'auto_applied'
    assert token_client(other_agent).get(PROPOSALS, {'status': 'auto_applied'}).json()['results'] == []


# ------------------------------------------------------------------ the caller asks for a person


def noted(user, company, text, given=None, **more):
    return create_proposal(user, {'kind': 'note', 'target_collection': 'company', 'target_id': str(company.pk),
                                  'patch': {'notes': text}, **(given or evidence(company)), **more}, via='job')


def test_a_change_waits_when_its_caller_asks_for_a_click(agent, person, quiet):
    """It works in one direction only: nothing a caller sends lets a change through that would wait."""
    company, _ = quiet
    given, because = evidence(company), {'click_because': 'nobody checked the wording.'}
    asked, _ = noted(agent, company, 'They like jazz.', given, **because)
    assert (asked.status, asked.wait_code) == ('proposed', 'click_requested')
    assert asked.wait_detail == 'Always decided by a person: nobody checked the wording.'
    again, replayed = noted(agent, company, 'They like jazz.', given, **because)
    assert replayed and (again.pk, again.status) == (asked.pk, 'proposed')
    company.refresh_from_db()
    assert company.notes == 'Existing company note'
    assert decide(session_client(person), asked.pk, 'accept').status_code == 200
    company.refresh_from_db()
    assert 'They like jazz.' in company.notes


def test_without_a_reason_the_rules_decide_as_before(agent, quiet):
    company, _ = quiet
    assert noted(agent, company, 'They like jazz.')[0].status == 'auto_applied'
    assert noted(agent, company, 'They like soul.', click_because=' ')[0].status == 'auto_applied'
    with pytest.raises(ServiceError):
        noted(agent, company, 'They like funk.', click_because='x' * 201)
