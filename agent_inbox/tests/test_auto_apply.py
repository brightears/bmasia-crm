"""Changes applied without a person: which ones, when they wait, and undoing them. Synthetic data only."""
from datetime import timedelta

import pytest
from django.core import mail
from django.test import override_settings
from django.utils import timezone

from agent_inbox import auto_apply, policy
from agent_inbox.models import ChangeProposal
from agent_inbox.proposals import create_proposal, seen_version
from agent_inbox.tests.conftest import PROPOSALS, decide, make_user, session_client, token_client
from agent_inbox.validation import ServiceError
from crm_app.models import (
    AuditLog, Contact, Contract, Invoice, Opportunity, ProspectEnrollment, ProspectSequence, Quote, Task,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def automatic_on():
    with override_settings(AGENT_AUTO_APPLY_ENABLED=True):
        yield


def settle(*records):
    """Records last saved long before the evidence, as most are."""
    for record in records:
        type(record).objects.filter(pk=record.pk).update(updated_at=timezone.now() - timedelta(days=90))
        record.refresh_from_db()


@pytest.fixture
def deal(company):
    row = Opportunity.objects.create(company=company, name='Example lobby', stage='Contacted')
    settle(row)
    return row


@pytest.fixture
def quiet(company, contact):
    """A company and a contact who receives no billing email, both settled."""
    Contact.objects.filter(pk=contact.pk).update(receives_invoice_emails=False, receives_payment_emails=False)
    settle(company, contact)
    return company, contact


def evidence(**overrides):
    return {
        'evidence_quote': 'as written by the customer', 'evidence_source_system': 'google_chat',
        'evidence_source_ref': 'space/1', 'evidence_occurred_at': (timezone.now() - timedelta(hours=2)).isoformat(),
        **overrides,
    }


def update(user, record, patch, **overrides):
    collection = type(record).__name__.lower()
    return create_proposal(user, {
        'kind': 'field_update', 'target_collection': collection, 'target_id': str(record.pk), 'patch': patch,
        **evidence(**overrides),
    }, via='job')[0]


def create(user, kind, company, patch, **overrides):
    return create_proposal(user, {'kind': kind, 'company_id': str(company.pk), 'patch': patch,
                                  **evidence(**overrides)}, via='job')[0]


def undo(user, proposal, note='Wrong number', **body):
    return session_client(user), auto_apply.undo(
        fake_sign_in(user), proposal.pk, {'note': note, 'seen_version': seen_version(proposal), **body})


def fake_sign_in(user):
    """A website sign-in, as auth_method recognises it (a user and no token)."""
    from types import SimpleNamespace
    return SimpleNamespace(user=user, auth=None, META={}, GET={}, method='POST', path='')


# ------------------------------------------------------------------ the switch and who may


@pytest.mark.parametrize('value', [False, None, 'True', 1, 'yes'])
def test_anything_but_a_real_true_leaves_the_change_waiting(agent, quiet, value):
    company, _ = quiet
    with override_settings(AGENT_AUTO_APPLY_ENABLED=value):
        proposal = update(agent, company, {'phone': '+66 2 111 2222'})
    company.refresh_from_db()
    assert (proposal.status, proposal.wait_code) == ('proposed', 'switched_off')
    assert company.phone == '+66 2 000 0000' and proposal.auto_applied_at is None


def test_the_switch_is_off_by_default():
    from bmasia_crm import settings as configured
    assert getattr(configured, 'AGENT_AUTO_APPLY_ENABLED', False) is False


def test_turning_the_switch_on_does_not_release_what_waits(agent, quiet):
    company, _ = quiet
    with override_settings(AGENT_AUTO_APPLY_ENABLED=False):
        waiting = update(agent, company, {'phone': '+66 2 111 2222'})
    again = update(agent, company, {'phone': '+66 2 111 2222'})
    assert again.pk == waiting.pk and again.status == 'proposed'


def test_admin_role_or_an_api_token_is_not_enough(quiet):
    company, _ = quiet
    account = make_user('headless-admin', role='Admin')
    token_client(account)
    assert policy.is_agent_account(account) and not policy.may_apply_automatically(account)
    assert update(account, company, {'phone': '+66 2 111 2222'}).wait_code == 'not_an_agent'


def test_a_retired_or_disabled_agent_is_not_enough(quiet, agent):
    company, _ = quiet
    assert update(make_user('ruby', role='Admin'), company, {'phone': '+66 2 111 2222'}).wait_code == 'not_an_agent'
    agent.is_active = False
    agent.save()
    assert update(agent, company, {'phone': '+66 2 111 3333'}).wait_code == 'not_an_agent'


def test_a_named_service_user_without_a_token_or_a_request_is_enough(quiet):
    company, _ = quiet
    reader = make_user('mail-reader', role='Sales')
    with override_settings(AGENT_INBOX_AGENT_USERNAMES=['mail-reader']):
        proposal = update(reader, company, {'phone': '+66 2 111 2222'})
        task = create(reader, 'task', company, {'title': 'Call back'})
    assert proposal.status == task.status == 'auto_applied'
    assert Task.objects.get(pk=task.applied_record_id).created_by == reader


# ------------------------------------------------------------------ what is applied, and how it is recorded


def test_a_safe_change_is_applied_and_recorded_as_automatic(agent, quiet):
    company, _ = quiet
    proposal = update(agent, company, {'phone': '+66 2 111 2222'})
    company.refresh_from_db()
    assert proposal.status == 'auto_applied' and company.phone == '+66 2 111 2222'
    assert proposal.reviewer is None and proposal.reviewer_username == '' and proposal.reviewed_at is None
    row = AuditLog.objects.get(pk=proposal.applied_audit_id)
    data = row.additional_data
    assert row.user == agent and row.changes['phone'] == {'before': '+66 2 000 0000', 'after': '+66 2 111 2222'}
    assert data['applied_automatically'] is True and data['applied_via'] == 'auto_apply'
    assert data['applied_by_agent'] == 'theo' and data['evidence_source_ref'] == 'space/1'
    assert proposal.evidence_quote not in str(data), 'a purged source must not leave its text in the history'
    assert proposal.history[-1]['action'] == 'applied automatically'


COMPANY_FIELDS = {'phone': '+66 2 111 2222', 'email': 'new@riverside.example.com', 'website': 'https://new.example.com',
                  'address_line1': '2 Example Road', 'address_line2': 'Floor 2', 'city': 'Phuket', 'state': 'Phuket',
                  'postal_code': '83000', 'country': 'Vietnam'}
CONTACT_FIELDS = {'name': 'Pat Example-Lee', 'email': 'pat.new@riverside.example.com', 'phone': '+66 81 111 1111',
                  'mobile': '+66 81 222 2222', 'title': 'Director', 'department': 'Operations',
                  'linkedin_url': 'https://www.linkedin.com/in/pat-example'}


@pytest.mark.parametrize('field', sorted(COMPANY_FIELDS))
def test_each_company_detail_is_automatic(agent, quiet, field):
    company, _ = quiet
    assert update(agent, company, {field: COMPANY_FIELDS[field]}).status == 'auto_applied'
    company.refresh_from_db()
    assert getattr(company, field) == COMPANY_FIELDS[field]


@pytest.mark.parametrize('field', sorted(CONTACT_FIELDS))
def test_each_contact_detail_is_automatic(agent, quiet, field):
    _, contact = quiet
    assert update(agent, contact, {field: CONTACT_FIELDS[field]}).status == 'auto_applied'
    contact.refresh_from_db()
    assert getattr(contact, field) == CONTACT_FIELDS[field]


def test_every_automatic_field_is_covered_here():
    updates = policy.CHANGE_CLASSES['field_update']
    automatic = {c: {f for f, name in fields.items() if name == policy.AUTOMATIC} for c, fields in updates.items()}
    assert automatic['company'] == set(COMPANY_FIELDS)
    assert automatic['contact'] == set(CONTACT_FIELDS) | {'preferred_contact_method'}
    assert automatic['opportunity'] == {'stage', 'follow_up_date'}


def test_a_note_is_added_and_earlier_notes_stay(agent, quiet):
    company, _ = quiet
    proposal = create_proposal(agent, {'kind': 'note', 'target_collection': 'company', 'target_id': str(company.pk),
                                       'patch': {'notes': 'Closed on Mondays'}, **evidence()}, via='job')[0]
    company.refresh_from_db()
    assert proposal.status == 'auto_applied' and company.notes == 'Existing company note\n\nClosed on Mondays'


def test_a_new_contact_is_added_inactive_and_receives_no_email(agent, quiet):
    company, _ = quiet
    proposal = create(agent, 'new_contact', company, {'name': 'Sam Example', 'email': 'sam@riverside.example.com'})
    created = Contact.objects.get(pk=proposal.applied_record_id)
    assert proposal.status == 'auto_applied' and created.is_active is False and created.is_primary is False
    assert not any(getattr(created, f.name) for f in Contact._meta.concrete_fields if f.name.startswith('receives_'))


@pytest.mark.parametrize('stage', ['Quotation Sent', 'Contract Sent'])
def test_a_deal_moves_between_open_stages(agent, deal, stage):
    assert update(agent, deal, {'stage': stage, 'follow_up_date': '2027-02-01'}).status == 'auto_applied'
    deal.refresh_from_db()
    assert deal.stage == stage and str(deal.follow_up_date) == '2027-02-01'


# ------------------------------------------------------------------ what waits for a click


@pytest.mark.parametrize('patch', [
    {'legal_entity_name': 'Example Riverside Co., Ltd.'}, {'tax_id': '0000000000001'},
    {'billing_entity': 'BMAsia (Thailand) Co., Ltd.'},
    {'phone': '+66 2 111 2222', 'tax_id': '0000000000001'},
])
def test_company_billing_details_wait_and_so_does_a_mixed_change(agent, person, quiet, patch):
    company, _ = quiet
    proposal = update(agent, company, patch)
    company.refresh_from_db()
    assert (proposal.status, proposal.wait_code) == ('proposed', 'needs_click')
    assert company.phone == '+66 2 000 0000' and company.tax_id == ''
    assert decide(session_client(person), proposal.pk, 'accept').status_code == 200
    company.refresh_from_db()
    assert all(getattr(company, key) == value for key, value in patch.items())


@pytest.mark.parametrize('flags', [
    {'receives_invoice_emails': True}, {'receives_payment_emails': True}, {'is_primary': True},
    {'contact_type': 'Billing'}, {'notification_types': ['invoice']},
])
def test_the_email_of_someone_who_receives_invoices_waits(agent, quiet, flags):
    _, contact = quiet
    Contact.objects.filter(pk=contact.pk).update(**flags)
    proposal = update(agent, contact, {'email': 'pat.new@riverside.example.com', 'title': 'Director'})
    contact.refresh_from_db()
    assert proposal.wait_code == 'needs_click' and contact.title == 'Manager'
    assert update(agent, contact, {'phone': '+66 81 111 1111'}).status == 'auto_applied'


CLOSING = [
    {'stage': 'Won', 'actual_close_date': '2026-12-20'},
    {'stage': 'Lost', 'actual_close_date': '2026-12-20', 'lost_reason': 'price'},
    {'expected_value': '1200.00'}, {'currency': 'USD'}, {'stage': 'Quotation Sent', 'expected_value': '1200.00'},
]


@pytest.mark.parametrize('patch', CLOSING)
def test_money_and_closing_a_deal_wait_and_a_click_applies_them(agent, person, deal, patch):
    valid = {code for code, _ in Opportunity.LOST_REASON_CHOICES if code and code != Opportunity.DUPLICATE}
    if 'lost_reason' in patch:
        patch = {**patch, 'lost_reason': sorted(valid)[0]}
    proposal = update(agent, deal, patch)
    deal.refresh_from_db()
    assert proposal.wait_code == 'needs_click' and deal.stage == 'Contacted' and deal.expected_value is None
    assert decide(session_client(person), proposal.pk, 'accept').status_code == 200
    deal.refresh_from_db()
    assert all(str(getattr(deal, key)) == value for key, value in patch.items())


def test_reopening_a_closed_deal_waits(agent, deal):
    Opportunity.objects.filter(pk=deal.pk).update(stage='Lost')
    assert update(agent, deal, {'stage': 'Contacted'}).wait_code == 'needs_click'


def test_closing_needs_the_day_and_a_duplicate_is_never_marked(agent, deal):
    for patch, code in (({'stage': 'Won'}, 'close_date_required'),
                        ({'stage': 'Lost', 'actual_close_date': '2026-12-20', 'lost_reason': 'duplicate'},
                         'invalid_value')):
        with pytest.raises(ServiceError) as caught:
            update(agent, deal, patch)
        assert caught.value.code == code


def test_the_write_path_refuses_money_even_if_the_rules_were_wrong(agent, deal, monkeypatch):
    monkeypatch.setattr(policy, 'classify', lambda *args: policy.ChangeClass(policy.AUTOMATIC))
    for patch in ({'expected_value': '9.00'}, {'stage': 'Won', 'actual_close_date': '2026-12-20'}):
        proposal = update(agent, deal, patch)
        assert (proposal.status, proposal.wait_code) == ('proposed', 'apply_refused')
    deal.refresh_from_db()
    assert deal.stage == 'Contacted' and deal.expected_value is None


# ------------------------------------------------------------------ evidence, newer changes, rivals


@pytest.mark.parametrize('missing, code', [
    ({'evidence_occurred_at': ''}, 'no_evidence_date'), ({'evidence_source_system': '', 'evidence_source_ref': ''},
                                                         'no_evidence'),
])
def test_incomplete_evidence_waits(agent, quiet, missing, code):
    company, _ = quiet
    assert update(agent, company, {'phone': '+66 2 111 2222'}, **missing).wait_code == code


def person_edits(person, record, field, value):
    before = getattr(record, field)
    setattr(record, field, value)
    record.save()
    AuditLog.objects.create(user=person, action='UPDATE', model_name=type(record).__name__,
                            record_id=str(record.pk), changes={field: {'old': before, 'new': value}})


def test_a_value_a_person_changed_after_the_source_said_it_waits(agent, person, quiet):
    company, _ = quiet
    person_edits(person, company, 'phone', '+66 2 999 9999')
    proposal = update(agent, company, {'phone': '+66 2 111 2222'})
    company.refresh_from_db()
    assert proposal.wait_code == 'changed_since_evidence' and company.phone == '+66 2 999 9999'
    assert update(agent, company, {'city': 'Phuket'}).status == 'auto_applied', 'another field is not affected'


def test_a_save_without_history_after_the_source_waits(agent, quiet):
    company, _ = quiet
    company.save()
    assert update(agent, company, {'phone': '+66 2 111 2222'}).wait_code == 'changed_since_evidence'


def test_an_older_source_never_replaces_a_newer_one(agent, other_agent, quiet):
    company, _ = quiet
    now = timezone.now()
    assert update(agent, company, {'phone': '+66 2 111 2222'},
                  evidence_occurred_at=(now - timedelta(hours=1)).isoformat()).status == 'auto_applied'
    late = update(other_agent, company, {'phone': '+66 2 333 3333'},
                  evidence_occurred_at=(now - timedelta(hours=5)).isoformat())
    assert late.wait_code == 'changed_since_evidence'
    late.delete()
    newer = update(other_agent, company, {'phone': '+66 2 444 4444'},
                   evidence_occurred_at=(now - timedelta(minutes=30)).isoformat())
    assert newer.status == 'auto_applied'


def test_another_open_suggestion_for_the_same_field_makes_it_wait(agent, other_agent, quiet):
    company, _ = quiet
    with override_settings(AGENT_AUTO_APPLY_ENABLED=False):
        update(agent, company, {'phone': '+66 2 111 2222'})
    assert update(other_agent, company, {'phone': '+66 2 333 3333'}).wait_code == 'conflict'


def test_an_inactive_or_moved_target_and_a_known_contact_wait(agent, quiet, other_company):
    company, contact = quiet
    assert create(agent, 'new_contact', company,
                  {'name': contact.name, 'email': 'x@riverside.example.com'}).wait_code == 'not_acceptable'
    Contact.objects.filter(pk=contact.pk).update(is_active=False)
    assert update(agent, contact, {'title': 'Director'}).wait_code == 'inactive'


def test_a_record_that_changes_between_storing_and_applying_waits(agent, quiet, monkeypatch):
    """The other writer commits after the snapshot was taken and before the locks are."""
    company, _ = quiet
    real = auto_apply.attempt

    def late(*args):
        type(company).objects.filter(pk=company.pk).update(phone='+66 2 999 9999')
        return real(*args)
    monkeypatch.setattr(auto_apply, 'attempt', late)
    proposal = update(agent, company, {'phone': '+66 2 111 2222'})
    company.refresh_from_db()
    assert proposal.wait_code == 'record_changed' and company.phone == '+66 2 999 9999'


def test_an_unexpected_error_leaves_it_waiting_and_the_record_alone(agent, quiet, monkeypatch):
    company, _ = quiet
    monkeypatch.setattr(auto_apply, '_undo_data', lambda *args: 1 / 0)
    proposal = update(agent, company, {'phone': '+66 2 111 2222'})
    company.refresh_from_db()
    assert (proposal.status, proposal.wait_code) == ('proposed', 'apply_error')
    assert company.phone == '+66 2 000 0000' and not AuditLog.objects.filter(record_id=str(company.pk)).exists()


def test_the_daily_cap_makes_the_next_one_wait_per_agent(agent, other_agent, quiet):
    company, contact = quiet
    with override_settings(AGENT_AUTO_APPLY_DAILY_CAP='1'):
        assert update(agent, company, {'phone': '+66 2 111 2222'}).status == 'auto_applied'
        assert update(agent, company, {'city': 'Phuket'}).wait_code == 'daily_cap'
        assert update(other_agent, contact, {'title': 'Director'}).status == 'auto_applied'


@pytest.mark.parametrize('value, cap', [('0', 0), (0, 0), ('25', 25), ('many', 100), (True, 100), (-3, 100)])
def test_the_cap_setting(value, cap):
    with override_settings(AGENT_AUTO_APPLY_DAILY_CAP=value):
        assert policy.auto_apply_daily_cap() == cap


# ------------------------------------------------------------------ repeats


def test_a_retry_returns_the_first_one(agent, quiet):
    company, _ = quiet
    body = {'kind': 'task', 'company_id': str(company.pk), 'patch': {'title': 'Call back'}, **evidence()}
    first, _ = create_proposal(agent, dict(body), via='job')
    again, replayed = create_proposal(agent, dict(body), via='job')
    assert replayed and again.pk == first.pk and Task.objects.count() == 1


def test_a_deal_may_go_back_and_move_on_again_on_a_newer_source(agent, person, deal):
    first = update(agent, deal, {'stage': 'Quotation Sent'})
    assert first.status == 'auto_applied'
    long_ago = timezone.now() - timedelta(days=30)
    ChangeProposal.objects.filter(pk=first.pk).update(auto_applied_at=long_ago)
    AuditLog.objects.filter(record_id=str(deal.pk)).update(timestamp=long_ago)
    Opportunity.objects.filter(pk=deal.pk).update(stage='Contacted', updated_at=long_ago)
    deal.refresh_from_db()
    assert update(agent, deal, {'stage': 'Quotation Sent'}).status == 'auto_applied'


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
    settle(company, contract)
    documents = [list(model.objects.order_by('pk').values()) for model in (Contract, Quote, Invoice)]
    applied = [
        update(agent, deal, {'stage': 'Quotation Sent'}), update(agent, deal, {'stage': 'Contract Sent'}),
        update(agent, deal, {'follow_up_date': '2027-02-01'}), update(agent, company, dict(COMPANY_FIELDS)),
        update(agent, contact, dict(CONTACT_FIELDS)),
        create(agent, 'new_contact', company, {'name': 'Sam Example', 'email': 'sam@riverside.example.com'}),
        create(agent, 'task', company, {'title': 'Call back', 'related_contract': str(contract.pk)}),
    ]
    assert [p.status for p in applied] == ['auto_applied'] * len(applied), [p.wait_code for p in applied]
    assert mail.outbox == [] and ProspectEnrollment.objects.count() == 0
    assert [list(model.objects.order_by('pk').values()) for model in (Contract, Quote, Invoice)] == documents


# ------------------------------------------------------------------ undo


def test_undo_puts_the_earlier_value_back_and_is_on_record(agent, person, quiet):
    company, _ = quiet
    proposal = update(agent, company, {'phone': '+66 2 111 2222'})
    with override_settings(AGENT_AUTO_APPLY_ENABLED=False):  # undo works after the stop
        _, undone = undo(person, proposal)
    company.refresh_from_db()
    assert company.phone == '+66 2 000 0000' and undone.status == 'undone'
    assert undone.undone_by == person and undone.undo_note == 'Wrong number' and undone.reviewer is None
    row = AuditLog.objects.get(pk=undone.undo_audit_id)
    assert row.user == person and row.additional_data['applied_via'] == 'auto_apply_undo'
    assert [entry['action'] for entry in undone.history] == ['applied automatically', 'undone']
    with pytest.raises(ServiceError) as caught:
        undo(person, undone)
    assert caught.value.code == 'not_undoable'


def test_an_agent_does_not_raise_an_undone_change_again(agent, person, quiet):
    company, _ = quiet
    undo(person, update(agent, company, {'phone': '+66 2 111 2222'}))
    with pytest.raises(ServiceError) as caught:
        update(agent, company, {'phone': '+66 2 111 2222'})
    assert caught.value.code == 'previously_undone'


@pytest.mark.parametrize('back_again', [False, True])
def test_undo_is_refused_once_a_person_changed_the_value(agent, person, quiet, back_again):
    company, _ = quiet
    proposal = update(agent, company, {'phone': '+66 2 111 2222'})
    company.refresh_from_db()
    person_edits(person, company, 'phone', '+66 2 999 9999')
    if back_again:
        person_edits(person, company, 'phone', '+66 2 111 2222')
    with pytest.raises(ServiceError) as caught:
        undo(person, proposal)
    assert caught.value.code == 'record_changed' and 'Nothing was undone' in caught.value.detail
    company.refresh_from_db()
    assert company.phone == ('+66 2 111 2222' if back_again else '+66 2 999 9999')


def test_undo_is_not_blocked_by_a_change_to_another_field(agent, person, quiet):
    company, _ = quiet
    first = update(agent, company, {'phone': '+66 2 111 2222'})
    update(agent, company, {'city': 'Phuket'})
    undo(person, first)
    company.refresh_from_db()
    assert (company.phone, company.city) == ('+66 2 000 0000', 'Phuket')


def test_undoing_a_new_contact_or_task_retires_it_and_deletes_nothing(agent, person, quiet):
    company, _ = quiet
    contact = create(agent, 'new_contact', company, {'name': 'Sam Example', 'email': 'sam@riverside.example.com'})
    task = create(agent, 'task', company, {'title': 'Call back'})
    undo(person, contact)
    undo(person, task)
    row = Contact.objects.get(pk=contact.applied_record_id)
    assert row.is_active is False and 'undone by reviewer-person' in row.notes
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

    def note(text):
        return create_proposal(agent, {'kind': 'note', 'target_collection': 'company', 'target_id': str(company.pk),
                                       'patch': {'notes': text}, **evidence()}, via='job')[0]
    first, second = note('One'), note('Two')
    with pytest.raises(ServiceError):
        undo(person, first)
    undo(person, second)
    company.refresh_from_db()
    assert company.notes == 'Existing company note\n\nOne'


def test_only_a_listed_reviewer_with_the_current_view_may_undo(agent, person, quiet):
    company, _ = quiet
    proposal = update(agent, company, {'phone': '+66 2 111 2222'})
    for user, body, code in ((agent, {}, 'human_review_required'),
                             (make_user('someone-else', role='Admin'), {}, 'not_a_reviewer'),
                             (person, {'seen_version': 'old'}, 'stale_view'), (person, {'note': ''}, 'invalid')):
        with pytest.raises(ServiceError) as caught:
            undo(user, proposal, **body)
        assert caught.value.code == code
    company.refresh_from_db()
    assert company.phone == '+66 2 111 2222'


def test_a_waiting_change_cannot_be_undone(agent, person, quiet):
    company, _ = quiet
    with pytest.raises(ServiceError) as caught:
        undo(person, update(agent, company, {'tax_id': '0000000000001'}))
    assert caught.value.code == 'not_undoable'


def test_the_api_reads_automatic_rows_and_agents_see_only_their_own(agent, other_agent, person, quiet):
    company, _ = quiet
    proposal = update(agent, company, {'phone': '+66 2 111 2222'})
    rows = session_client(person).get(PROPOSALS, {'status': 'auto_applied'}).json()['results']
    assert [row['id'] for row in rows] == [str(proposal.pk)] and rows[0]['status'] == 'auto_applied'
    assert token_client(other_agent).get(PROPOSALS, {'status': 'auto_applied'}).json()['results'] == []
