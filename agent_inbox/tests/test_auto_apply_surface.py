"""How automatic changes show in the REST API, the MCP tools, submit_change, the admin and redaction."""
import json

import pytest
from django.contrib import admin
from django.test import override_settings

from agent_inbox import auto_apply, mcp_tools, policy, redaction
from agent_inbox.activities import record_activity
from agent_inbox.models import ChangeProposal, UnfinishedRedaction
from agent_inbox.proposals import create_proposal
from agent_inbox.submit import outcome_of, submit_change
from agent_inbox.tests.conftest import (
    PROPOSALS, activity_body, decide, jwt_client, make_user, session_client, token_client,
)
from agent_inbox.tests.test_auto_apply import (  # noqa: F401 (fixtures)
    OLD_SITE, OTHER_SITE, READER, SITE, automatic_on, create, emptied, evidence, now, quiet, undo, update, waiting,
)
from agent_inbox.validation import ServiceError
from crm_app.models import Company

pytestmark = pytest.mark.django_db


def change(company, patch, **extra):
    return {'kind': 'field_update', 'target_collection': 'company', 'target_id': str(company.pk), 'patch': patch,
            **evidence(company, patch), **extra}


# ------------------------------------------------------------------ REST


def test_with_the_shipped_settings_a_change_waits_and_the_reply_says_so(agent, quiet):
    company, _ = quiet
    with override_settings(AGENT_AUTO_APPLY_ENABLED=False, AGENT_AUTO_APPLY_USERNAMES=[],
                           AGENT_INBOX_TRUSTED_RECORDER_USERNAMES=[]):
        reply = token_client(agent).post(PROPOSALS, change(company, {'website': SITE}), format='json')
    data = reply.json()
    company.refresh_from_db()
    assert reply.status_code == 201 and company.website == OLD_SITE
    assert (data['status'], data['outcome'], data['outcome_code']) == ('proposed', 'waiting', 'switched_off')
    assert data['wait_code'] == 'switched_off' and data['auto_applied_at'] is None


def test_the_create_reply_carries_the_outcome(agent, quiet):
    company, _ = quiet
    client = token_client(agent)
    body = change(company, {'website': SITE})
    first, again = (client.post(PROPOSALS, body, format='json') for _ in range(2))
    assert (first.status_code, first.json()['outcome'], first.json()['status']) == (201, 'applied', 'auto_applied')
    assert first.json()['auto_applied_at'] and first.json()['reviewer_username'] == ''
    assert (again.status_code, again.json()['outcome'], again.json()['replayed']) == (200, 'applied', True)
    held = client.post(PROPOSALS, change(company, {'tax_id': '0000000000001'}), format='json').json()
    assert (held['outcome'], held['outcome_code'], held['wait_code']) == ('waiting', 'needs_click', 'needs_click')
    assert held['click_reasons'] and held['wait_detail'] in held['outcome_detail']
    refused = client.post(PROPOSALS, change(company, {'name': 'Another name'}), format='json')
    assert refused.status_code >= 400 and refused.json()['outcome'] == 'refused' and refused.json()['code']


@pytest.mark.parametrize('off', ['AGENT_AUTO_APPLY_ENABLED', 'CHANGE_PROPOSALS_ENABLED'])
def test_the_undo_endpoint_works_after_either_stop(agent, person, quiet, off):
    company, _ = quiet
    proposal = update(agent, company, {'website': SITE})
    with override_settings(**{off: False}):
        reply = decide(jwt_client(person), proposal.pk, 'undo', note='Wrong site')
    data = reply.json()
    company.refresh_from_db()
    assert reply.status_code == 200, data
    assert company.website == OLD_SITE and data['status'] == 'undone' and data['undo_note'] == 'Wrong site'
    assert data['undone_by_username'] == person.username and data['undone_at'] and data['undo_audit_id']


def test_the_undo_endpoint_refuses_agents_other_people_and_old_views(agent, person, quiet):
    company, _ = quiet
    proposal = update(agent, company, {'website': SITE})
    bystander = make_user('someone-else', role='Admin')
    for client, body, status in ((token_client(agent), {}, 403), (jwt_client(bystander), {}, 403),
                                 (token_client(person), {}, 403), (jwt_client(person), {'seen_version': 'old'}, 409)):
        reply = decide(client, proposal.pk, 'undo', note='Wrong', **body)
        assert reply.status_code == status, reply.json()
    company.refresh_from_db()
    assert company.website == SITE


def test_the_page_learns_what_is_on_and_that_undo_does_not_depend_on_it(agent, person):
    def read(client, **settings):
        with override_settings(**settings):
            return client.get(f'{PROPOSALS}allowlist/').json()

    on = read(jwt_client(person))
    off = read(jwt_client(person), AGENT_AUTO_APPLY_ENABLED=False, CHANGE_PROPOSALS_ENABLED=False)
    assert (on['auto_apply_enabled'], off['auto_apply_enabled'], off['proposals_enabled']) == (True, False, False)
    assert 'undo' in on['supports'] and 'undo' in off['supports']
    assert on['you_can_review'] is off['you_can_review'] is True, 'about the person, not the switches'
    assert read(token_client(agent))['you_can_review'] is False


def test_the_list_sorts_by_when_a_change_was_applied(agent, person, quiet):
    company, contact = quiet
    first = update(agent, company, {'website': SITE})
    second = update(agent, contact, {'title': 'Director'})
    undo(person, second)
    client = session_client(person)
    query = {'status': ['auto_applied', 'undone']}
    newest = client.get(PROPOSALS, {**query, 'ordering': '-auto_applied_at'}).json()['results']
    oldest = client.get(PROPOSALS, {**query, 'ordering': 'auto_applied_at'}).json()['results']
    assert [row['id'] for row in newest] == [str(second.pk), str(first.pk)]
    assert [row['id'] for row in oldest] == [str(first.pk), str(second.pk)]


# ------------------------------------------------------------------ server code and MCP


def test_server_code_submits_without_a_request(quiet):
    company, _ = quiet
    with override_settings(AGENT_INBOX_AGENT_USERNAMES=[READER], AGENT_AUTO_APPLY_USERNAMES=[READER]):
        reader = make_user(READER)
        body = change(company, {'website': SITE})
        done, again = submit_change(reader, body), submit_change(reader, body)
        held = submit_change(reader, change(company, {'tax_id': '0000000000001'}))
        refused = submit_change(reader, change(company, {'name': 'Another name'}))
    assert (done.outcome, done.code, done.record_id) == ('applied', '', str(company.pk)) and done.audit_id
    assert again.replayed and again.proposal_id == done.proposal_id
    assert (held.outcome, held.code) == ('waiting', 'needs_click') and 'Nothing has been changed' in held.detail
    assert refused.outcome == 'refused' and refused.code and not refused.proposal_id


def test_server_code_cannot_submit_as_a_person_or_while_proposals_are_off(agent, person, quiet):
    company, _ = quiet
    assert submit_change(person, change(company, {'website': SITE})).code == 'not_an_agent_account'
    assert submit_change(None, change(company, {'website': SITE})).code == 'not_authenticated'
    with override_settings(CHANGE_PROPOSALS_ENABLED=False):
        assert submit_change(agent, change(company, {'website': SITE})).code == 'not_enabled'
    assert not ChangeProposal.objects.exists()


def test_the_outcome_when_somebody_was_a_moment_faster(agent, other_agent, person, quiet):
    company, contact = quiet
    slower = waiting(agent, contact, {'title': 'Director'})
    assert update(other_agent, contact, {'title': 'Director', 'department': 'Operations'}).status == 'auto_applied'
    same = outcome_of(auto_apply.attempt(slower))
    assert (same.outcome, same.code, same.record_id) == ('applied', 'already_applied', str(contact.pk))
    assert slower.status == 'superseded'
    older = waiting(agent, company, {'website': SITE})
    waiting(agent, company, {'website': OTHER_SITE})
    with pytest.raises(ServiceError) as caught:
        outcome_of(auto_apply.attempt(older))
    assert (caught.value.status, caught.value.code) == (409, 'superseded')


def test_a_change_that_was_replaced_before_it_was_applied_is_a_refusal_everywhere(agent, quiet, monkeypatch):
    company, _ = quiet
    monkeypatch.setattr(mcp_tools, '_caller', lambda: agent)

    def too_late(proposal):
        ChangeProposal.objects.filter(pk=proposal.pk).update(status='superseded')
        proposal.refresh_from_db()
    monkeypatch.setattr(auto_apply, 'attempt', too_late)
    rest = token_client(agent).post(PROPOSALS, change(company, {'website': SITE}), format='json')
    body = change(company, {'website': OTHER_SITE})
    body['patch_json'] = json.dumps(body.pop('patch'))
    tool = json.loads(mcp_tools.propose_change(**body))
    assert rest.status_code == tool['status'] == 409 and tool['ok'] is False
    for reply in (rest.json(), tool):
        assert (reply['outcome'], reply['code']) == ('refused', 'superseded') and reply['detail']
        assert ChangeProposal.objects.filter(pk=reply['proposal_id']).exists()
    direct = submit_change(agent, change(company, {'website': 'https://third.example.com'}))
    assert (direct.outcome, direct.code, direct.http_status) == ('refused', 'superseded', 409) and direct.proposal_id


def test_the_mcp_tools_say_what_happened(agent, person, quiet, monkeypatch):
    company, _ = quiet
    monkeypatch.setattr(mcp_tools, '_caller', lambda: agent)

    def propose(patch):
        body = change(company, patch)
        body['patch_json'] = json.dumps(body.pop('patch'))
        return json.loads(mcp_tools.propose_change(**body))

    done, held, refused = propose({'website': SITE}), propose({'tax_id': '0000000000001'}), propose({'name': 'Other'})
    assert (done['ok'], done['outcome'], done['status']) == (True, 'applied', 'auto_applied')
    assert done['record_id'] == str(company.pk) and done['audit_id'] and 'expires_at' not in done
    assert (held['ok'], held['outcome'], held['code']) == (True, 'waiting', 'needs_click') and held['expires_at']
    assert (refused['ok'], refused['outcome']) == (False, 'refused') and refused['code']
    undo(person, ChangeProposal.objects.get(pk=done['id']), note='Wrong site')
    listed = json.loads(mcp_tools.list_proposals(status='undone'))['proposals']
    assert [(row['id'], row['undo_note']) for row in listed] == [(done['id'], 'Wrong site')]
    assert listed[0]['auto_applied_at'] and listed[0]['undone_at']


def test_the_mcp_text_names_every_field_that_may_be_sent():
    from crm_app.mcp import propose_change
    for targets in policy.PROPOSAL_ALLOWLIST.values():
        for fields in targets.values():
            assert [name for name in fields if name not in propose_change.__doc__] == []


def test_the_admin_shows_automatic_rows_read_only(agent, person, quiet, rf):
    company, _ = quiet
    proposal = update(agent, company, {'website': SITE})
    view = admin.site._registry[ChangeProposal]
    request = rf.get('/')
    request.user = person
    assert 'auto_applied_at' in view.list_display
    assert {'undo_data', 'undo_note', 'wait_code', 'click_reasons'} <= set(view.get_readonly_fields(request, proposal))
    assert not view.has_change_permission(request, proposal)


# ------------------------------------------------------------------ redaction


LINK = 'https://linkedin.com/in/pat'


def everything_in(proposal):
    return json.dumps({k: v for k, v in proposal.__dict__.items() if k[0] != '_'}, default=str)


def purge(proposal):
    result = redaction.redact_for_source('gmail', proposal.activity.source_ref)
    proposal.refresh_from_db()
    return result


def test_redaction_keeps_what_undoing_an_automatic_note_needs(agent, person, quiet):
    company, _ = quiet
    proposal = update(agent, company, {'notes': 'Lobby closes in May'}, kind='note')
    assert proposal.status == 'auto_applied'
    result = purge(proposal)
    assert [row['proposal_id'] for row in result['applied_text_to_review']] == [str(proposal.pk)]
    assert proposal.evidence_quote == '' and proposal.patch == {'notes': 'Lobby closes in May'}
    assert 'Lobby closes' not in json.dumps(proposal.undo_data)
    undone = undo(person, proposal, note='They wrote: Lobby closes in May')
    company.refresh_from_db()
    assert company.notes == 'Existing company note'
    undone.refresh_from_db()
    assert 'Lobby closes' not in everything_in(undone), 'the purge does not come back for what the undo needed'
    assert (undone.status, undone.patch, undone.undo_note, undone.undo_data) == ('undone', {}, '', None)


def test_redaction_clears_an_undone_note_and_lists_its_history_for_review(agent, person, quiet):
    company, _ = quiet
    proposal = undo(person, update(agent, company, {'notes': 'Lobby closes in May'}, kind='note'),
                    note='They wrote: Lobby closes in May')
    result = purge(proposal)
    assert (proposal.status, proposal.patch, proposal.applied_patch) == ('undone', {}, None)
    assert (proposal.undo_note, proposal.undo_data) == ('', None)
    assert [row['audit_id'] for row in result['applied_text_to_review']] == [str(proposal.applied_audit_id)]
    assert result['applied_text_to_review'][0]['undo_audit_id'] == str(proposal.undo_audit_id)
    assert 'Lobby closes' not in everything_in(proposal)
    assert redaction.redact_for_source('gmail', proposal.activity.source_ref)['proposals'] == 0


def test_a_later_note_keeps_no_copy_of_a_purged_one_and_can_still_be_undone(agent, person, quiet):
    company, _ = quiet
    before = waiting(agent, company, {'notes': 'From before'}, kind='note')
    first = update(agent, company, {'notes': 'Lobby closes in May'}, kind='note')
    second = update(agent, company, {'notes': 'New lobby music'}, kind='note')
    held = waiting(agent, company, {'notes': 'Ask about the pool'}, kind='note')
    assert 'Lobby closes' not in json.dumps(second.undo_data)
    # As they were stored until December 2026.
    ChangeProposal.objects.filter(pk__in=[second.pk, held.pk]).update(
        current_values={'notes': 'Existing company note\n\nLobby closes in May'})
    ChangeProposal.objects.filter(pk=before.pk).update(current_values={'notes': 'Existing company note'})
    purge(first)
    for row in (before, second, held):
        row.refresh_from_db()
        assert 'Lobby closes' not in everything_in(row)
    assert before.current_values == {'notes': 'Existing company note'}
    assert second.current_values == held.current_values == {'notes': policy.NOTES_NOT_KEPT}
    undo(person, second)
    company.refresh_from_db()
    assert company.notes == 'Existing company note\n\nLobby closes in May'


def test_a_note_suggested_after_the_purge_copies_nothing_but_is_shown_with_the_notes(agent, person, quiet):
    company, contact = quiet
    purge(update(agent, company, {'notes': 'Lobby closes in May'}, kind='note'))
    later = waiting(agent, company, {'notes': 'Ask about the pool'}, kind='note')
    assert 'Lobby closes' not in everything_in(later) and later.current_values == {'notes': policy.NOTES_NOT_KEPT}
    path = f'{PROPOSALS}{later.pk}/'
    client = session_client(person)
    for shown in (client.get(path).json(), client.get(PROPOSALS, {'kind': 'note', 'status': 'proposed'}).json()[
            'results'][0], decide(client, later.pk, 'accept', seen_version='old').json()['proposal']):
        assert 'Lobby closes in May' in shown['current_values']['notes'], 'as the record has it now'
    assert token_client(agent).get(path).json()['current_values'] == later.current_values
    seen = client.get(path).json()['seen_version']
    Company.objects.filter(pk=company.pk).update(notes='Cleaned')
    assert client.get(path).json()['current_values'] == {'notes': 'Cleaned'}
    assert decide(client, later.pk, 'accept', seen_version=seen).status_code == 200, 'the notes are only context'
    assert client.get(path).json()['current_values'] == {'notes': policy.NOTES_NOT_KEPT}
    empty = waiting(agent, contact, {'notes': 'Speaks Thai'}, kind='note')
    Company.objects.filter(pk=company.pk).update(notes='')
    assert waiting(agent, company, {'notes': 'First note'}, kind='note').current_values == {'notes': ''}
    contact.company = Company.objects.create(name='Example Elsewhere', billing_entity='BMAsia Limited')
    contact.save()
    assert client.get(f'{PROPOSALS}{empty.pk}/').json()['current_values'] == {'notes': policy.NOTES_NOT_KEPT}


def test_showing_the_notes_costs_the_same_for_a_whole_page(agent, person, quiet, django_assert_num_queries):
    from agent_inbox.proposals import current_notes
    company, contact = quiet
    rows = [waiting(agent, record, {'notes': text}, kind='note')
            for record in (company, contact) for text in ('One', 'Two', 'Three')]
    with django_assert_num_queries(2):
        assert set(current_notes(rows)) == {row.pk for row in rows}


def test_what_a_reviewer_cut_out_goes_with_the_message(agent, person, quiet):
    proposal = waiting(agent, quiet[1], {'title': 'Director', 'department': 'Secret plans'})
    reply = decide(session_client(person), proposal.pk, 'accept-with-edits', drop_fields=['department'])
    assert reply.status_code == 200, reply.json()
    purge(proposal)
    assert (proposal.status, proposal.patch, proposal.applied_patch) == (
        'edited', {'title': 'Director'}, {'title': 'Director'})
    assert 'secret plans' not in everything_in(proposal).casefold()


@pytest.mark.parametrize('new_key', [False, True])
@pytest.mark.parametrize('how', ['rejected', 'undone', 'undone after the purge', 'cut out'])
def test_a_purge_does_not_make_the_crm_forget_what_a_person_refused(agent, person, quiet, how, new_key):
    company, contact = quiet
    emptied(contact, 'phone', 'mobile')
    refused = {'mobile': '+66 81 222 2222', 'department': 'Operations'}
    if how == 'rejected':
        old = waiting(agent, contact, refused)
        decide(session_client(person), old.pk, 'reject', reason='No')
    elif how == 'cut out':
        old = waiting(agent, contact, {**refused, 'title': 'Director'})
        decide(session_client(person), old.pk, 'accept-with-edits', drop_fields=list(refused))
    else:
        old = update(agent, contact, refused)
        assert old.status == 'auto_applied', old.wait_detail
        if how == 'undone':
            undo(person, old)
    old.refresh_from_db()
    purge(old)
    if how == 'undone after the purge':
        undo(person, old)
        old.refresh_from_db()
    purge(old)  # a second purge changes nothing
    stored = everything_in(old)
    assert [text for text in ('Operations', 'operations', '+66 81', '6681222') if text in stored] == []
    with override_settings(**({'SECRET_KEY': 'another-key-for-this-test'} if new_key else {})):
        # The same number written differently, as the other kind of number, with something new.
        again = update(agent, contact, {'phone': '+66812222222', 'linkedin_url': LINK}, **now())
        assert again.wait_code == 'refused_before', again.wait_detail
        other = update(agent, contact, {'linkedin_url': LINK}, **now())
        assert other.status == 'auto_applied', other.wait_detail
        person_new = {'name': 'Sam Example', 'email': 'sam@riverside.example.com', 'phone': '+66 81 222 2222'}
        assert create(agent, 'new_contact', company, person_new).wait_code == 'refused_before'


@pytest.mark.parametrize('kind, first, again, other', [
    ('task', {'title': 'Call back', 'description': 'Ask about it'}, {'title': 'call back!'}, {'title': 'Send photos'}),
    ('new_contact', {'name': 'Sam Example', 'email': 'sam@riverside.example.com'},
     {'name': 'sam  example', 'email': 'other@riverside.example.com'},
     {'name': 'Lee Example', 'email': 'lee@riverside.example.com'}),
])
def test_refused_new_records_are_remembered_too(agent, person, quiet, kind, first, again, other):
    old = create(agent, kind, quiet[0], first)
    undo(person, old)
    old.refresh_from_db()
    purge(old)
    assert create(agent, kind, quiet[0], again).wait_code == 'refused_before'
    assert create(agent, kind, quiet[0], other).status == 'auto_applied'


@pytest.mark.parametrize('earlier', ['', 'One', 'One\n\nTwo'])
def test_undoing_a_note_leaves_the_earlier_notes(agent, person, quiet, earlier):
    company, _ = quiet
    Company.objects.filter(pk=company.pk).update(notes=earlier)
    undo(person, update(agent, company, {'notes': 'Three\n\nand more'}, kind='note'))
    company.refresh_from_db()
    assert company.notes == earlier


@pytest.mark.parametrize('kind, patch', [
    ('task', {'title': 'Call about the pool bar', 'description': 'They want the pool bar closed'}),
    ('new_contact', {'name': 'Sam Poolbar', 'email': 'pool@riverside.example.com', 'notes': 'Runs the pool bar'}),
])
@pytest.mark.parametrize('undo_first', [True, False])
def test_a_purged_task_or_contact_is_blanked_once_undone_and_listed(agent, person, quiet, kind, patch, undo_first):
    proposal = create(agent, kind, quiet[0], patch)
    assert proposal.status == 'auto_applied', proposal.wait_detail
    if undo_first:
        undo(person, proposal)
    row = purge(proposal)['applied_text_to_review'][0]
    assert (row['target_collection'], row['target_id']) == (proposal.target_collection, proposal.applied_record_id)
    assert row['audit_id'] == str(proposal.applied_audit_id) and bool(row['undo_audit_id']) is undo_first
    if not undo_first:
        undo(person, proposal)
        proposal.refresh_from_db()
    assert (proposal.status, proposal.patch, proposal.applied_patch) == ('undone', {}, None)
    assert 'pool' not in everything_in(proposal).casefold()


def test_a_purged_rejected_change_is_blanked_and_cannot_be_reopened(agent, person, quiet):
    company, _ = quiet
    proposal = waiting(agent, company, {'website': SITE})
    client = session_client(person)
    assert decide(client, proposal.pk, 'reject', reason='No').status_code == 200
    purge(proposal)
    assert (proposal.status, proposal.patch) == ('rejected', {}) and SITE not in everything_in(proposal)
    reply = decide(client, proposal.pk, 'reopen', note='Look again')
    assert (reply.status_code, reply.json()['code']) == (409, 'source_redacted')


def test_a_redacted_message_no_longer_lets_a_change_through(agent, quiet):
    company, _ = quiet
    proposal = waiting(agent, company, {'website': SITE})
    purge(proposal)
    assert proposal.status == 'superseded'
    with pytest.raises(ServiceError):
        update(agent, company, {'website': SITE}, given={'evidence_quote': SITE,
                                                       'activity_id': str(proposal.activity_id)})
    company.refresh_from_db()
    assert company.website == OLD_SITE


# ------------------------------------------------------------------ purged, and the clean-up is still open


def test_while_a_clean_up_is_open_nothing_new_rests_on_that_message(agent, person, quiet):
    """The text is still here then, but only until the clean-up is finished."""
    company, contact = quiet
    old = waiting(agent, company, {'website': SITE})
    other = waiting(agent, contact, {'department': 'Operations'})
    entry = UnfinishedRedaction.objects.create(source_system='gmail', source_ref=old.evidence_source_ref)
    reader, client = make_user(READER), session_client(person)

    def body(**given):
        return {'kind': 'note', 'target_collection': 'company', 'target_id': str(company.pk),
                'patch': {'notes': 'Call them'}, 'evidence_quote': old.evidence_quote, **given}
    named = {'evidence_source_system': 'gmail', 'evidence_source_ref': f'<{old.evidence_source_ref}>'}
    for write in (lambda: create_proposal(agent, body(activity_id=str(old.activity_id)), via='job'),
                  lambda: create_proposal(agent, body(**named), via='job'),
                  lambda: create_proposal(person, body(**named), via='ui'),
                  lambda: record_activity(reader, activity_body(
                      company, source_ref=named['evidence_source_ref'], idempotency_key='test:again-0001'), via='job')):
        with pytest.raises(ServiceError) as caught:
            write()
        assert (caught.value.status, caught.value.code) == (409, 'source_redacted')
    for action, extra in (('accept', {}), ('accept-with-edits', {'edits': {'website': OTHER_SITE}})):
        reply = decide(client, old.pk, action, **extra)
        assert (reply.status_code, reply.json()['code']) == (409, 'source_redacted')
    auto_apply.attempt(old)
    company.refresh_from_db()
    assert (old.status, old.wait_code, company.website) == ('proposed', 'source_redacted', OLD_SITE)

    # A message that was never purged is not affected.
    assert auto_apply.attempt(other).status == 'auto_applied', other.wait_detail
    assert update(agent, company, {'notes': 'Lobby closes in May'}, kind='note').status == 'auto_applied'

    assert redaction.retry_unfinished()['cleared'] == 1
    old.refresh_from_db()
    assert old.status == 'superseded' and old.patch == {}
    assert not UnfinishedRedaction.objects.filter(pk=entry.pk).exists()


def test_undoing_while_a_clean_up_is_open_removes_the_text(agent, person, quiet):
    proposal = update(agent, quiet[0], {'notes': 'Lobby closes in May'}, kind='note')
    UnfinishedRedaction.objects.create(source_system='gmail', source_ref=proposal.evidence_source_ref)
    undo(person, proposal)
    proposal.refresh_from_db()
    assert proposal.status == 'undone' and 'Lobby closes' not in everything_in(proposal)
