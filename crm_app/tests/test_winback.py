"""Win-back agent: churn detection, human-only sending, feedback and insights.

Claude is never called: ``winback_service._ask_claude`` is patched in every test that
drafts, and the web-search research call is patched for the whole module.
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

import pytest
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from crm_app.models import (
    ChurnInsightReport, Contact, Contract, ContractServiceLocation, EmailLog, WinBackCandidate,
)
from crm_app.services import winback_service
from crm_app.services.winback_service import WinBackError
from crm_app.tests.factories import CompanyFactory, ContactFactory, UserFactory

TODAY = date(2026, 11, 28)
_seq = iter(range(1, 10_000))


def make_contract(company, status='Expired', end=TODAY - timedelta(days=30), service_type='beat_breeze_yearly',
                  start=None, **extra):
    return Contract.objects.create(
        company=company,
        contract_number=f'WB-{next(_seq):05d}',
        contract_type='Annual',
        service_type=service_type,
        status=status,
        start_date=start or (end - timedelta(days=365) if end else TODAY - timedelta(days=365)),
        end_date=end,
        value=Decimal('870.00'),
        currency='USD',
        **extra,
    )


def make_churned(name='Sunset Spa', **kw):
    company = CompanyFactory(name=name)
    contact = ContactFactory(company=company, email=f'gm@{name.lower().replace(" ", "")}.example',
                             is_primary=True)
    contract = make_contract(company, **kw)
    ContractServiceLocation.objects.create(contract=contract, location_name='Lobby', platform='beatbreeze')
    ContractServiceLocation.objects.create(contract=contract, location_name='Spa', platform='beatbreeze')
    return company, contact, contract


DRAFT = {'subject': 'We miss you at Sunset Spa',
         'body_html': '<p>Dear Ann,</p><script>alert(1)</script><p onclick="x()">Hello</p><a href="x">link</a>',
         'personalisation_notes': 'Used 2 zones and spa industry.',
         'pain_points': ['Promotions change weekly'], 'pitch_angle': 'AI Radio for their weekly promos.'}

REAL_RESEARCH = winback_service._ask_claude_research
RESEARCH = ('Current status: open, new branch in Phuket (source).', [{'title': 'News', 'url': 'https://n.example/a'}],
            'claude-opus-5-5')


@pytest.fixture(autouse=True)
def api_drafter(settings):
    """Most tests here cover the API path (the backup). Session tests switch it back."""
    settings.WINBACK_DRAFTER = 'api'


@pytest.fixture(autouse=True)
def no_web_research():
    with mock.patch.object(winback_service, '_ask_claude_research', return_value=RESEARCH) as research:
        yield research


def fake_claude(draft=DRAFT, polished=None):
    """Stand-in for _ask_claude: answers the draft call and the anti-slop edit call."""
    calls = []

    def answer(system, prompt, schema, **kwargs):
        calls.append((system, prompt, schema))
        if schema is winback_service._POLISH_SCHEMA:
            if polished is not None:
                return polished(len(calls)), 'claude-opus-5-5'
            body = prompt.split('<email>\n', 1)[1].rsplit('\n</email>', 1)[0]
            return {'subject': draft['subject'], 'body_html': body, 'what_changed': 'Cut filler.'}, 'claude-opus-5-5'
        return draft, 'claude-opus-5-5'

    answer.calls = calls
    return answer


# ------------------------------------------------------------------ detection

def test_expired_contract_without_successor_is_churn():
    company, contact, contract = make_churned()
    rows = winback_service.find_churned(today=TODAY)
    assert [r['company'] for r in rows] == [company]
    assert rows[0]['product'] == 'beatbreeze'
    assert rows[0]['signal'] == 'expired'


def test_renewed_or_live_customer_is_not_churn():
    company, _, _ = make_churned('Renewed Hotel')
    make_contract(company, status='Active', start=TODAY - timedelta(days=29), end=TODAY + timedelta(days=330))
    company2, _, _ = make_churned('Draft Cafe')
    make_contract(company2, status='Draft', start=TODAY + timedelta(days=5), end=TODAY + timedelta(days=370))
    assert winback_service.find_churned(today=TODAY) == []


def test_window_and_product_filters():
    make_churned('Old Bar', end=TODAY - timedelta(days=400))
    company, _, _ = make_churned('Soundtrack Mall', service_type='soundtrack_essential_yearly')
    assert winback_service.find_churned(today=TODAY, product='beatbreeze') == []
    assert [r['company'] for r in winback_service.find_churned(today=TODAY, product='soundtrack')] == [company]


def test_cancelled_and_lifecycle_churn_count_one_offs_do_not():
    a = CompanyFactory(name='Cancelled Co')
    make_contract(a, status='Cancelled', end=TODAY - timedelta(days=10))
    b = CompanyFactory(name='Churn Record Co')
    make_contract(b, status='Active', end=TODAY - timedelta(days=5), lifecycle_type='churn',
                  lifecycle_effective_date=TODAY - timedelta(days=5))
    c = CompanyFactory(name='Setup Only Co')
    make_contract(c, service_type='one_time_setup')
    names = {r['company'].name: r['signal'] for r in winback_service.find_churned(today=TODAY)}
    assert names == {'Cancelled Co': 'cancelled', 'Churn Record Co': 'lifecycle_churn'}


def test_scan_is_idempotent_and_flags_missing_contact():
    make_churned()
    lonely = CompanyFactory(name='No Contact Ltd')
    make_contract(lonely)
    first = winback_service.scan(today=TODAY)
    assert len(first['created']) == 2
    statuses = {c.company.name: c.status for c in first['created']}
    assert statuses == {'Sunset Spa': 'identified', 'No Contact Ltd': 'needs_contact'}
    spa = WinBackCandidate.objects.get(company__name='Sunset Spa')
    assert spa.zones == 2 and spa.annual_value == Decimal('870.00')
    second = winback_service.scan(today=TODAY)
    assert second['created'] == [] and second['already_listed'] == 2


def test_unsubscribed_contact_is_not_picked():
    company, contact, contract = make_churned()
    contact.unsubscribed = True
    contact.save()
    assert winback_service.pick_contact(company, contract) is None


# --------------------------------------------------------------------- drafting

def test_draft_waits_for_review_and_sends_nothing(no_web_research):
    make_churned()
    candidate = winback_service.scan(today=TODAY)['created'][0]
    ask = fake_claude()
    with mock.patch.object(winback_service, '_ask_claude', side_effect=ask):
        winback_service.draft_email(candidate)
    candidate.refresh_from_db()
    assert candidate.status == 'pending_review'
    assert candidate.offer == winback_service.default_offer()
    assert '<script' not in candidate.draft_body_html and 'onclick' not in candidate.draft_body_html
    assert '<a' not in candidate.draft_body_html
    assert EmailLog.objects.count() == 0
    assert no_web_research.call_count == 1
    assert candidate.research_brief.startswith('Current status')
    assert candidate.research_sources[0]['url'] == 'https://n.example/a'
    assert 'AI Radio' in candidate.pitch_angle and 'Promotions change weekly' in candidate.pitch_angle
    (draft_system, draft_prompt, _), (polish_system, polish_prompt, _) = ask.calls
    assert 'Sunset Spa' in draft_prompt and '2 months free' in draft_prompt
    assert 'new branch in Phuket' in draft_prompt  # the research reaches the writer
    assert 'AI Radio' in draft_system and 'Volume sensor' in draft_system  # the playbook
    assert 'Never make them the pitch' in draft_system
    assert 'No AI slop' in polish_system and 'No AI slop eval' in polish_system  # the skill and its eval
    assert 'Dear Ann' in polish_prompt
    assert 'Anti-slop edit: Cut filler.' in candidate.personalisation_notes


def test_fresh_research_is_reused_and_can_be_refreshed(no_web_research):
    make_churned()
    candidate = winback_service.scan(today=TODAY)['created'][0]
    with mock.patch.object(winback_service, '_ask_claude', side_effect=fake_claude()):
        winback_service.draft_email(candidate)
        winback_service.draft_email(candidate)
        assert no_web_research.call_count == 1
        winback_service.draft_email(candidate, refresh_research=True)
    assert no_web_research.call_count == 2


def test_failed_research_does_not_block_the_draft(no_web_research):
    no_web_research.side_effect = WinBackError('search down')
    make_churned()
    candidate = winback_service.scan(today=TODAY)['created'][0]
    ask = fake_claude()
    with mock.patch.object(winback_service, '_ask_claude', side_effect=ask):
        winback_service.draft_email(candidate)
    assert candidate.status == 'pending_review'
    assert 'No research available' in ask.calls[0][1]


def test_slop_left_after_the_edit_gets_a_second_pass_then_is_flagged():
    make_churned()
    candidate = winback_service.scan(today=TODAY)['created'][0]
    sloppy = {**DRAFT, 'body_html': '<p>Dear Ann,</p><p>We would love to elevate your guest journey \u2014 truly.</p>'}

    def polished(n):
        # first edit leaves the slop, second fixes the dash but keeps "elevate"
        if n == 2:
            return {'subject': 'Sunset Spa', 'body_html': sloppy['body_html'], 'what_changed': 'x'}
        return {'subject': 'Sunset Spa', 'body_html': '<p>Dear Ann,</p><p>We would love to elevate it.</p>',
                'what_changed': 'y'}

    ask = fake_claude(draft=sloppy, polished=polished)
    with mock.patch.object(winback_service, '_ask_claude', side_effect=ask):
        winback_service.draft_email(candidate)
    assert len(ask.calls) == 3
    assert 'em dash' in ask.calls[2][1] and 'elevate' in ask.calls[2][1]
    assert candidate.quality_flags == ['slop word "elevate"']


def test_slop_lint():
    assert winback_service.slop_lint('Hi', '<p>Thanks, Ann. Can we talk on Tuesday?</p>') == []
    flags = winback_service.slop_lint(
        'Unlock more', "<p>I hope this email finds you well. It's not just music but a journey \u2014 wow!!</p>")
    assert 'slop word "unlock"' in flags and 'em dash' in flags
    assert 'slop phrase "i hope this email finds you"' in flags
    assert any(f.startswith('binary contrast') for f in flags)
    assert 'more than one exclamation mark' in flags


def test_research_collects_sources_and_resumes_paused_turns(settings):
    settings.ANTHROPIC_API_KEY = 'test'
    paused = mock.Mock(stop_reason='pause_turn', content=[mock.Mock(type='server_tool_use')])
    done = mock.Mock(stop_reason='end_turn', model='claude-opus-5-5', content=[
        mock.Mock(type='web_search_tool_result', content=[mock.Mock(url='https://a.example', title='A')]),
        mock.Mock(type='text', text='Current status: open.', citations=[mock.Mock(url='https://b.example', title='B')]),
        mock.Mock(type='web_search_tool_result', content=mock.Mock(error_code='max_uses_exceeded')),
    ])
    client = mock.Mock()
    client.beta.messages.create.side_effect = [paused, done]
    with mock.patch.object(winback_service, '_client', return_value=client):
        text, sources, model = REAL_RESEARCH(winback_service._RESEARCH_SYSTEM, 'Research X')
    assert text == 'Current status: open.'
    assert [s['url'] for s in sources] == ['https://a.example', 'https://b.example']
    second = client.beta.messages.create.call_args_list[1].kwargs
    assert second['messages'][1] == {'role': 'assistant', 'content': paused.content}
    assert second['tools'][0]['type'] == 'web_search_20260209'


def test_context_includes_history_but_not_private_text():
    from crm_app.models import Opportunity, Ticket
    company, contact, _ = make_churned()
    Ticket.objects.create(company=company, subject='Lobby player offline again', description='SECRET wifi password',
                          category='technical', priority='high', status='closed')
    Opportunity.objects.create(company=company, name='Renewal 2026', stage='Lost', competitors='Spotify Business',
                               pain_points='Weekly promotions need new announcements', notes='PRIVATE deal note')
    candidate = winback_service.scan(today=TODAY)['created'][0]
    context = str(winback_service.build_context(candidate))
    assert 'Lobby player offline again' in context and 'Weekly promotions' in context and 'Spotify' in context
    assert 'SECRET' not in context and 'PRIVATE' not in context


def test_research_endpoint_stores_brief(no_web_research):
    make_churned()
    candidate = winback_service.scan(today=TODAY)['created'][0]
    response = api_for(UserFactory(role='Sales')).post(f'/api/v1/winback-candidates/{candidate.pk}/research/')
    assert response.status_code == 200, response.content
    assert response.data['research_brief'].startswith('Current status')
    assert EmailLog.objects.count() == 0


def test_context_leaves_out_notes():
    company, _, _ = make_churned()
    company.notes = 'PRIVATE internal note'
    company.save()
    candidate = winback_service.scan(today=TODAY)['created'][0]
    assert 'PRIVATE' not in str(winback_service.build_context(candidate))


# ---------------------------------------------------------------------- the API

def api_for(user, token=False):
    client = APIClient()
    if token:
        client.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=user).key}')
    else:
        client.force_authenticate(user)
    return client


@pytest.fixture
def pending():
    make_churned()
    candidate = winback_service.scan(today=TODAY)['created'][0]
    with mock.patch.object(winback_service, '_ask_claude', side_effect=fake_claude()):
        winback_service.draft_email(candidate)
    return candidate


@mock.patch('crm_app.services.email_service.EmailService.send_email', return_value=(True, 'ok'))
def test_person_approves_and_email_sends_once(send, pending):
    user = UserFactory(role='Sales')
    client = api_for(user)
    url = f'/api/v1/winback-candidates/{pending.id}/approve/'
    resp = client.post(url, {'subject': 'Edited subject', 'body_html': '<p>Edited</p>'}, format='json')
    assert resp.status_code == 200, resp.content
    pending.refresh_from_db()
    assert pending.status == 'sent' and pending.final_subject == 'Edited subject'
    assert pending.reviewer == user
    assert send.call_count == 1
    assert send.call_args.kwargs['email_type'] == 'winback'
    # A second click cannot send again.
    assert client.post(url, {}, format='json').status_code == 400
    assert send.call_count == 1


@mock.patch('crm_app.services.email_service.EmailService.send_email', return_value=(True, 'ok'))
def test_api_token_cannot_send(send, pending):
    resp = api_for(UserFactory(role='Sales'), token=True).post(
        f'/api/v1/winback-candidates/{pending.id}/approve/', {}, format='json')
    assert resp.status_code == 403
    assert send.call_count == 0
    pending.refresh_from_db()
    assert pending.status == 'pending_review'


def test_other_roles_cannot_see_candidates(pending):
    resp = api_for(UserFactory(role='Finance')).get('/api/v1/winback-candidates/')
    assert resp.status_code == 403


@mock.patch('crm_app.services.email_service.EmailService.send_email', return_value=(False, 'SMTP down'))
def test_failed_send_returns_draft_to_review(send, pending):
    resp = api_for(UserFactory(role='Admin')).post(
        f'/api/v1/winback-candidates/{pending.id}/approve/', {}, format='json')
    assert resp.status_code == 400
    pending.refresh_from_db()
    assert pending.status == 'pending_review' and 'SMTP down' in pending.send_error


def test_scan_endpoint_and_skip():
    make_churned()
    client = api_for(UserFactory(role='Sales'))
    with mock.patch.object(winback_service, 'business_today', return_value=TODAY):
        resp = client.post('/api/v1/winback-candidates/scan/', {'product': 'beatbreeze'}, format='json')
    assert resp.status_code == 200 and resp.json()['created'] == 1
    cid = resp.json()['candidates'][0]['id']
    assert client.post(f'/api/v1/winback-candidates/{cid}/skip/', {}, format='json').status_code == 200
    assert WinBackCandidate.objects.get(id=cid).status == 'skipped'


# --------------------------------------------------------------- feedback/insights

FEEDBACK = {'churn_reason': 'price', 'churn_reason_detail': 'Budget cut after renovation.',
            'sentiment': 'neutral', 'win_back_likelihood': 'medium',
            'suggested_next_step': 'Offer a 6-month plan.'}


def test_feedback_is_classified(pending):
    with mock.patch.object(winback_service, '_ask_claude', return_value=(FEEDBACK, 'm')):
        resp = api_for(UserFactory(role='Sales')).post(
            f'/api/v1/winback-candidates/{pending.id}/feedback/',
            {'text': 'Too expensive this year', 'source': 'call'}, format='json')
    assert resp.status_code == 200
    pending.refresh_from_db()
    assert pending.status == 'replied' and pending.churn_reason == 'price'


def test_reply_matches_sent_candidate_by_message_id(pending):
    log = EmailLog.objects.create(company=pending.company, contact=pending.contact, email_type='winback',
                                  from_email='a@b.c', to_email=pending.contact.email, subject='s',
                                  body_html='b', status='sent', message_id='<abc@bmasia>')
    pending.status = 'sent'
    pending.email_log = log
    pending.save()
    assert winback_service.match_reply('<abc@bmasia>', '', 'someone@else.example') == pending
    with mock.patch.object(winback_service, '_ask_claude', return_value=(FEEDBACK, 'm')):
        winback_service.record_feedback(pending, 'We closed the spa', source='email_reply',
                                        message_id='<r1@x>')
    assert '<r1@x>' in pending.reply_message_id


def test_insights_report_saved(pending):
    plan = {'summary': 'One customer left over price.', 'plan_markdown': '## 5-step improvement plan\n1. ...'}
    with mock.patch.object(winback_service, '_ask_claude', return_value=(plan, 'claude-opus-5-5')) as ask:
        report = winback_service.generate_insights(today=TODAY)
    assert report.candidate_count == 1 and ChurnInsightReport.objects.count() == 1
    assert 'churned_customers' in ask.call_args.args[1]


def test_insights_need_candidates():
    with pytest.raises(WinBackError):
        winback_service.generate_insights(today=TODAY)


def test_reply_checker_records_winback_reply_only(pending):
    from email.message import EmailMessage
    from crm_app.services.reply_detection_service import ReplyDetectionService

    log = EmailLog.objects.create(company=pending.company, contact=pending.contact, email_type='winback',
                                  from_email='a@b.c', to_email=pending.contact.email, subject='s',
                                  body_html='b', status='sent', message_id='<wb1@bmasia>')
    pending.status = 'sent'
    pending.email_log = log
    pending.save()

    msg = EmailMessage()
    msg['From'] = pending.contact.email
    msg['Subject'] = 'Re: We miss you'
    msg['Message-ID'] = '<reply1@client>'
    msg['In-Reply-To'] = '<wb1@bmasia>'
    msg['Date'] = 'Fri, 27 Nov 2026 10:00:00 +0700'
    msg.set_content('Honestly the price went up and we closed one outlet.')
    conn = mock.Mock()
    conn.fetch.return_value = ('OK', [(b'1', msg.as_bytes())])

    service = ReplyDetectionService()
    stats = {'detected': 0, 'matched': 0, 'classified': 0, 'actions_taken': 0}
    with mock.patch.object(winback_service, '_ask_claude', return_value=(FEEDBACK, 'm')):
        service._process_email(conn, b'1', stats, dry_run=False, winback_only=True)
        service._process_email(conn, b'1', stats, dry_run=False, winback_only=True)  # seen already
    pending.refresh_from_db()
    assert pending.status == 'replied' and pending.churn_reason == 'price'
    assert pending.feedback_text.count('price went up') == 1
    assert stats['matched'] == 1


# ------------------------------------------------------------------ Mac session mode

SESSION_DRAFT = {
    'subject': 'Sunset Spa and your weekly promotions',
    'body_html': '<p>Dear Ann,</p><p>Your new Phuket branch could run its spa promotions on AI Radio.</p>'
                 '<script>x()</script>',
    'research_brief': 'Open; new Phuket branch.',
    'research_sources': [{'title': 'News', 'url': 'https://n.example/a'}, {'url': 'javascript:x'}],
    'pain_points': ['Weekly promotions'],
    'pitch_angle': 'AI Radio for promotions.',
    'personalisation_notes': 'Phuket branch.',
    'what_changed': 'Cut two filler lines.',
}


@pytest.fixture
def session_mode(settings):
    settings.WINBACK_DRAFTER = 'session'


@pytest.fixture
def agent():
    """The Mac session's agent token (an agent-policy principal with the Sales role)."""
    return api_for(UserFactory(username='sales', role='Sales'), token=True)


@pytest.fixture
def identified():
    make_churned()
    return winback_service.scan(today=TODAY)['created'][0]


def submitted(candidate, agent):
    resp = agent.post(f'/api/v1/winback-candidates/{candidate.pk}/submit-draft/', SESSION_DRAFT, format='json')
    assert resp.status_code == 200, resp.content
    candidate.refresh_from_db()
    return candidate


@pytest.mark.parametrize('stored, title', [
    (None, 'General Manager, BMAsia'), ('', 'General Manager, BMAsia'), ('Account Lead, BMAsia', 'Account Lead, BMAsia'),
])
def test_drafts_carry_the_sender_title(settings, session_mode, identified, stored, title):
    if stored is not None:
        settings.WINBACK_SENDER_TITLE = stored
    assert winback_service.build_context(identified)['sender_title'] == title
    assert winback_service.session_queue()['sender']['title'] == title


def test_session_mode_never_calls_claude_from_the_crm(session_mode, identified):
    with mock.patch.object(winback_service, '_client') as client:
        with pytest.raises(WinBackError):
            winback_service.draft_email(identified)
        with pytest.raises(WinBackError):
            winback_service.research_customer(identified)
        with pytest.raises(WinBackError):
            winback_service.generate_insights(today=TODAY)
    client.assert_not_called()


def test_draft_button_queues_for_the_session(session_mode, identified, agent):
    resp = api_for(UserFactory(role='Sales')).post(
        f'/api/v1/winback-candidates/{identified.pk}/draft/',
        {'offer': '3 months free', 'instructions': 'Mention the Phuket branch'}, format='json')
    assert resp.status_code == 202 and resp.data['queued'] is True
    queue = agent.get('/api/v1/winback-candidates/queue/').json()
    assert queue['drafter'] == 'session'
    item = queue['to_draft'][0]
    assert item['id'] == str(identified.pk)
    assert item['offer'] == '3 months free' and item['reviewer_instructions'] == 'Mention the Phuket branch'
    assert 'context' in item and item['to']['email'] == identified.contact.email
    assert 'Mia' in queue['playbook'] and queue['no_ai_slop_skill'] and queue['no_ai_slop_eval']
    assert EmailLog.objects.count() == 0


def test_session_hands_in_a_draft_for_review(session_mode, identified, agent):
    candidate = submitted(identified, agent)
    assert candidate.status == 'pending_review'
    assert '<script>' not in candidate.draft_body_html
    assert candidate.research_sources == [{'title': 'News', 'url': 'https://n.example/a'}]
    assert candidate.ai_model == winback_service.SESSION_MODEL_LABEL
    assert EmailLog.objects.count() == 0
    # Handed in, so it leaves the to-draft list.
    assert agent.get('/api/v1/winback-candidates/queue/').json()['to_draft'] == []


def test_session_draft_with_slop_is_flagged(session_mode, identified, agent):
    data = {**SESSION_DRAFT, 'body_html': '<p>We are thrilled \u2014 a game-changer!!</p>'}
    agent.post(f'/api/v1/winback-candidates/{identified.pk}/submit-draft/', data, format='json')
    identified.refresh_from_db()
    assert identified.quality_flags


@mock.patch('crm_app.services.email_service.EmailService.send_email', return_value=(True, 'ok'))
def test_agent_cannot_approve_send_skip_or_edit(send, session_mode, identified, agent):
    candidate = submitted(identified, agent)
    base = f'/api/v1/winback-candidates/{candidate.pk}'
    assert agent.post(f'{base}/approve-for-gmail/', {}, format='json').status_code == 403
    assert agent.post(f'{base}/approve/', {}, format='json').status_code == 403
    assert agent.post(f'{base}/skip/', {}, format='json').status_code == 403
    assert agent.post(f'{base}/draft/', {}, format='json').status_code == 403
    assert agent.patch(f'{base}/', {'outcome_notes': 'x'}, format='json').status_code == 403
    candidate.refresh_from_db()
    assert candidate.status == 'pending_review' and send.call_count == 0


def test_token_without_winback_policy_cannot_use_the_session_endpoints(session_mode, identified):
    stranger = api_for(UserFactory(username='someone', role='Sales'), token=True)
    resp = stranger.post(f'/api/v1/winback-candidates/{identified.pk}/submit-draft/', SESSION_DRAFT, format='json')
    assert resp.status_code == 403


@mock.patch('crm_app.services.email_service.EmailService.send_email', return_value=(True, 'ok'))
def test_person_approves_for_gmail_then_session_records_draft_and_send(send, session_mode, identified, agent):
    candidate = submitted(identified, agent)
    person = UserFactory(role='Sales')
    base = f'/api/v1/winback-candidates/{candidate.pk}'
    resp = api_for(person).post(f'{base}/approve-for-gmail/',
                                {'subject': 'Final subject', 'body_html': '<p>Final</p>'}, format='json')
    assert resp.status_code == 200, resp.content
    candidate.refresh_from_db()
    assert candidate.status == 'approved' and candidate.reviewer == person
    assert send.call_count == 0 and EmailLog.objects.count() == 0

    waiting = agent.get('/api/v1/winback-candidates/queue/').json()['approved_waiting_for_gmail']
    assert waiting[0]['subject'] == 'Final subject' and waiting[0]['gmail_draft_made'] is False
    assert agent.post(f'{base}/record-outreach/', {'state': 'gmail_draft'}, format='json').status_code == 200
    candidate.refresh_from_db()
    assert candidate.gmail_draft_at is not None

    sent = {'state': 'sent', 'message_id': '<gm1@mail.gmail.com>', 'sent_at': '2026-11-30T03:00:00Z'}
    assert agent.post(f'{base}/record-outreach/', sent, format='json').status_code == 200
    assert agent.post(f'{base}/record-outreach/', sent, format='json').status_code == 200  # retry: no-op
    candidate.refresh_from_db()
    assert candidate.status == 'sent' and candidate.outreach_message_id == '<gm1@mail.gmail.com>'
    assert EmailLog.objects.filter(email_type='winback').count() == 1
    assert send.call_count == 0
    candidate.contact.refresh_from_db()
    assert candidate.contact.last_contacted is not None


def test_session_cannot_record_a_send_before_approval(session_mode, identified, agent):
    candidate = submitted(identified, agent)
    resp = agent.post(f'/api/v1/winback-candidates/{candidate.pk}/record-outreach/',
                      {'state': 'sent', 'message_id': '<x@y>'}, format='json')
    assert resp.status_code == 400
    assert EmailLog.objects.count() == 0


def test_session_feedback_is_recorded_once(session_mode, identified, agent):
    candidate = submitted(identified, agent)
    candidate = winback_service.approve_for_gmail(candidate, UserFactory(role='Sales'))
    winback_service.record_outreach(candidate, 'sent', message_id='<gm2@x>')
    reply = {'text': 'We went with a cheaper provider.', 'message_id': '<reply1@x>', **FEEDBACK}
    url = f'/api/v1/winback-candidates/{candidate.pk}/session-feedback/'
    with mock.patch.object(winback_service, '_ask_claude') as ask:
        assert agent.post(url, reply, format='json').status_code == 200
        assert agent.post(url, reply, format='json').status_code == 200
    ask.assert_not_called()
    candidate.refresh_from_db()
    assert candidate.status == 'replied' and candidate.churn_reason == 'price'
    assert candidate.win_back_likelihood == 'medium'
    assert candidate.reply_message_id.split() == ['<reply1@x>']


def test_session_writes_the_insights_report(session_mode, identified, agent):
    with mock.patch.object(winback_service, 'business_today', return_value=TODAY):
        inputs = agent.get('/api/v1/churn-insights/inputs/').json()
        assert inputs['candidate_count'] == 1 and '5-step' in inputs['instructions']
        resp = agent.post('/api/v1/churn-insights/submit/',
                          {'summary': 'One spa left.', 'plan_markdown': '## 5-step improvement plan\n1. x'},
                          format='json')
    assert resp.status_code == 201, resp.content
    assert ChurnInsightReport.objects.get().ai_model == winback_service.SESSION_MODEL_LABEL
    assert agent.post('/api/v1/churn-insights/generate/', {}, format='json').status_code == 403
