"""Off by default, what has to be set before it runs, the command, the log, and the Claude client without a network."""
import io
import json
from decimal import Decimal

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from mail_to_crm import claude_model, conf, runner
from mail_to_crm.claude_model import MAX_OUTPUT_TOKENS, PRICES, ClaudeModel, ModelProblem, price
from mail_to_crm.models import MailReadRun, MailReadState
from mail_to_crm.reading import SCHEMA, SYSTEM
from mail_to_crm.tests.conftest import MAILBOX, OURS, READER
from mail_to_crm.tests.fake import FakeModel, NoModel, answer, case

PLAIN = 'The music in the lobby has stopped.'


@pytest.fixture(autouse=True)
def no_real_client(monkeypatch, request):
    """The command must never build a client in a test, not even one that would be blocked."""
    if 'claude' not in request.node.name:
        def refuse(*args, **kwargs):
            raise AssertionError('a model client was made')
        monkeypatch.setattr(runner, 'ClaudeModel', refuse)


def command(*args):
    out = io.StringIO()
    call_command('read_captured_mail', *args, stdout=out)
    return out.getvalue()


def rows():
    return {model._meta.label: list(model._base_manager.order_by('pk').values()) for model in apps.get_models()
            if model._meta.managed}


# ------------------------------------------------------------------ switches


def test_everything_is_off_and_empty_in_the_settings_file():
    text = open(f'{__file__.rsplit("/mail_to_crm/", 1)[0]}/bmasia_crm/settings.py', encoding='utf-8').read()
    lines = [line for line in text.splitlines() if line.startswith('MAIL_TO_CRM_')]
    assert len(lines) == 16
    for line in lines:
        name = line.split(' ')[0]
        wanted = {'MAIL_TO_CRM_ENABLED': 'default=False', 'MAIL_TO_CRM_MAX_ATTEMPTS': "default='3'",
                  'MAIL_TO_CRM_MAX_AGE_DAYS': "default='14'", 'MAIL_TO_CRM_ALL_CHANGES_WAIT': 'default=True',
                  'MAIL_TO_CRM_UNKNOWN_PER_SENDER': "default='3'", 'MAIL_TO_CRM_UNKNOWN_PER_COMPANY': "default='10'"}.get(name, "default=''")
        assert wanted in line


def test_everything_set_is_ready(ready):
    assert conf.problems() == []


@pytest.mark.parametrize('name, value, says', [
    ('MAIL_TO_CRM_ENABLED', False, 'MAIL_TO_CRM_ENABLED'), ('MAIL_TO_CRM_ENABLED', 'yes', 'MAIL_TO_CRM_ENABLED'),
    ('GOOGLE_CAPTURE_ENABLED', False, 'Mail capture is off'),
    ('MAIL_TO_CRM_MAILBOXES', [], 'MAILBOXES'), ('MAIL_TO_CRM_MAILBOXES', [f'Owner@{OURS}'], 'MAILBOXES'),
    ('MAIL_TO_CRM_MODEL', '', 'MODEL'), ('MAIL_TO_CRM_MODEL', 'some-other-model', 'MODEL'),
    ('MAIL_TO_CRM_INFERENCE_GEO', '', 'where mail is processed'), ('MAIL_TO_CRM_INFERENCE_GEO', 'moon', 'where mail is processed'),
    ('MAIL_TO_CRM_API_KEY_ENV', '', 'API_KEY_ENV'), ('MAIL_TO_CRM_API_KEY_ENV', 'NOT_SET_ANYWHERE', 'API_KEY_ENV'),
    ('MAIL_TO_CRM_API_KEY_ENV', 'invented-value', 'API_KEY_ENV'),
    ('MAIL_TO_CRM_DAILY_MESSAGES', '', 'DAILY_MESSAGES'), ('MAIL_TO_CRM_DAILY_MESSAGES', '0', 'DAILY_MESSAGES'),
    ('MAIL_TO_CRM_DAILY_USD', '', 'DAILY_USD'), ('MAIL_TO_CRM_DAILY_USD', 'NaN', 'DAILY_USD'),
    ('MAIL_TO_CRM_DAILY_USD', '-1', 'DAILY_USD'), ('MAIL_TO_CRM_DAILY_USD', 'Infinity', 'DAILY_USD'),
    ('MAIL_TO_CRM_PER_RUN', 'ten', 'PER_RUN'), ('MAIL_TO_CRM_TIMEOUT_SECONDS', '', 'TIMEOUT'),
    ('MAIL_TO_CRM_USERNAME', '', 'USERNAME'), ('MAIL_TO_CRM_USERNAME', 'nobody', 'does not exist'),
    ('AGENT_INBOX_AGENT_USERNAMES', [], 'AGENT_INBOX_AGENT_USERNAMES'),
    ('AGENT_INBOX_TRUSTED_RECORDER_USERNAMES', [], 'TRUSTED_RECORDER'),
    ('AGENT_ACTIVITY_WRITES_ENABLED', False, 'ACTIVITY_WRITES'), ('CHANGE_PROPOSALS_ENABLED', False, 'CHANGE_PROPOSALS'),
    ('CASE_ROUTING_ENABLED', False, 'CASE_ROUTING'),
    ('MAIL_TO_CRM_SUMMARY_COMPANY_ID', '', 'SUMMARY_COMPANY_ID'), ('MAIL_TO_CRM_SUMMARY_COMPANY_ID', 'ours', 'SUMMARY_COMPANY_ID'),
    ('MAIL_TO_CRM_SUMMARY_COMPANY_ID', '00000000-0000-4000-8000-000000000009', 'SUMMARY_COMPANY_ID'),
])
def test_one_missing_setting_stops_it(ready, mail, name, value, says):
    mail(PLAIN)
    with override_settings(**{name: value}):
        problems = conf.problems()
        assert len(problems) == 1 and says in problems[0]
        assert 'invented-value' not in problems[0]
        with pytest.raises(runner.NotReady):
            runner.run(NoModel())
    assert MailReadRun.objects.count() == MailReadState.objects.count() == 0


def test_the_service_account(ready):
    from rest_framework.authtoken.models import Token
    token = Token.objects.create(user=ready)
    assert 'has an API token' in conf.problems()[0]
    token.delete()
    ready.set_password('test-only-password')
    ready.save()
    assert 'has a password' in conf.problems()[0]
    ready.set_unusable_password()
    ready.is_active = False
    ready.save()
    assert 'not active' in conf.problems()[0]


def test_a_working_agent_cannot_be_the_reader(ready, people):
    from case_routing.models import CaseRoutingRule
    from crm_app.agent_policy import USERNAME_TO_PRINCIPAL
    CaseRoutingRule.objects.filter(topic='technical').update(agent=ready, is_active=False)
    assert ['working agent' in problem for problem in conf.problems()] == [True]
    CaseRoutingRule.objects.update(agent=None)
    name = sorted(USERNAME_TO_PRINCIPAL)[0]
    ready.username = name
    ready.save()
    lists = {key: [name] for key in ('AGENT_INBOX_AGENT_USERNAMES', 'AGENT_INBOX_TRUSTED_RECORDER_USERNAMES')}
    with override_settings(MAIL_TO_CRM_USERNAME=name, **lists):
        assert ['working agent' in problem for problem in conf.problems()] == [True]


def test_one_account_stores_and_submits_and_other_agents_get_no_mail_text(ready, mail, ann, company):
    """Why one account: the reader can cite what it stored, and no other agent can read or cite it."""
    from agent_inbox import policy
    from agent_inbox.models import Activity
    from agent_inbox.submit import submit_change
    from mail_to_crm.tests.fake import contact_change

    quote = 'My title is Director now.'
    mail(quote)
    run = runner.run(FakeModel(answer(contact_changes=[contact_change('title', 'Director', quote)])))
    assert run.changes_applied + run.changes_waiting == 1 and run.changes_refused == 0
    stored = Activity.objects.get()
    assert stored.recorded_by == ready and stored.restricted
    other = get_user_model().objects.create_user(username='other-agent', email=f'other-agent@{OURS}', role='Admin')
    change = {'kind': 'field_update', 'target_collection': 'contact', 'target_id': str(ann.pk),
              'company_id': str(company.pk), 'patch': {'department': 'Rooms'}, 'evidence_quote': quote,
              'activity_id': str(stored.pk), 'proposer_kind': 'ai'}
    # The same with the reader off the agent list, as two separate accounts would have it.
    for agents in ([READER, 'other-agent'], ['other-agent']):
        with override_settings(AGENT_INBOX_AGENT_USERNAMES=agents):
            outcome = submit_change(other, change)
            assert (outcome.outcome, outcome.code) == ('refused', 'activity_not_usable')
            assert not policy.can_read_activity_body(other, stored)
            assert bool(conf.problems()) is (READER not in agents)
    assert policy.can_read_activity_body(get_user_model().objects.get(username='sales-person'), stored)


def test_nothing_creates_the_account(people, mail):
    mail(PLAIN)
    with pytest.raises(CommandError, match='does not exist'):
        command()
    assert not get_user_model().objects.filter(username=READER).exists()


def test_without_a_rule_for_unclear_cases(reader):
    assert 'unclear' in conf.problems()[0]


# ------------------------------------------------------------------ the command


def test_the_command_while_switched_off(ready, mail):
    mail(PLAIN)
    with override_settings(MAIL_TO_CRM_ENABLED=False):
        before = rows()
        assert 'switched off' in command() and rows() == before
        assert 'switched off' in command('--try-again') and rows() == before


@pytest.mark.parametrize('switched_on', [True, False])
def test_a_dry_run_asks_no_model_and_writes_nothing(ready, mail, switched_on):
    read, person, skipped = mail(PLAIN), mail(PLAIN, matched=()), mail(PLAIN, subject='Salary for March')
    before = rows()
    with override_settings(MAIL_TO_CRM_ENABLED=switched_on), CaptureQueriesContext(connection, ) as queries:
        text = command('--dry-run')
    assert rows() == before
    assert not [q['sql'] for q in queries if q['sql'].split(' ')[0].upper() in ('INSERT', 'UPDATE', 'DELETE')]
    assert f'{read.pk}: would be read' in text
    assert f'{person.pk}: needs a person (no_company)' in text
    assert f'{skipped.pk}: never read (confidential)' in text
    assert ('Not ready' in text) is not switched_on
    for private in ('lobby', 'Ann', 'Salary', 'example.com'):
        assert private not in text


def test_the_command_reports_counts_and_no_mail_text(ready, mail, monkeypatch):
    mail(PLAIN)
    monkeypatch.setattr(runner, 'ClaudeModel', lambda *args: FakeModel(answer(cases=[case('technical', 'Silent.', PLAIN)])))
    text = command()
    assert 'Cases: 1 opened' in text and '1 calls, 1000 tokens in, 200 out, 0.0300 US dollars' in text
    assert 'lobby' not in text and 'example.com' not in text


def test_the_command_fails_loudly_when_the_run_does(ready, mail, monkeypatch):
    mail(PLAIN)
    monkeypatch.setattr(runner, 'ClaudeModel', lambda *args: FakeModel(ModelProblem('key_or_model_refused', stop=True, attempt=False)))
    with pytest.raises(CommandError, match='key_or_model_refused'):
        command()
    monkeypatch.setattr(runner, 'ClaudeModel', lambda *args: FakeModel())
    mail(PLAIN)
    with override_settings(MAIL_TO_CRM_DAILY_MESSAGES='2'):  # one call was made above; a limit is no failure
        assert 'daily_messages' in command()


def test_failed_messages_get_another_chance_on_request(ready, mail, monkeypatch):
    message = mail(PLAIN)
    MailReadState.objects.create(message=message, status='gave_up', attempts=3, checked_at=message.sent_at)
    monkeypatch.setattr(runner, 'ClaudeModel', lambda *args: FakeModel())
    assert '0 read' in command()
    assert '1 read' in command('--try-again')


# ------------------------------------------------------------------ the log


def test_the_log_is_read_only_and_holds_no_mail_text(ready, mail, client):
    mail(PLAIN, subject='Lobby')
    run = runner.run(FakeModel(answer(cases=[case('technical', 'Silent.', PLAIN)])))
    boss = get_user_model().objects.create_superuser(username='boss', email=f'boss@{OURS}', password='test-only-password')
    client.force_login(boss)
    for page in ('mailreadrun', 'mailreadstate'):
        base = f'/admin/mail_to_crm/{page}/'
        pk = run.pk if page == 'mailreadrun' else MailReadState.objects.get().pk
        for url in (base, f'{base}{pk}/change/'):
            answered = client.get(url, secure=True)
            assert answered.status_code == 200
            assert 'lobby' not in answered.content.decode().lower() and 'riverside' not in answered.content.decode()
        assert client.get(f'{base}add/', secure=True).status_code == 403
        assert client.post(f'{base}{pk}/delete/', {'post': 'yes'}, secure=True).status_code == 403
    boss.is_superuser = False
    boss.save()
    assert client.get('/admin/mail_to_crm/mailreadrun/', secure=True).status_code in (302, 403)


def test_the_tables_have_no_field_for_text():
    from django.db import models
    for table in (MailReadRun, MailReadState):
        for field in table._meta.concrete_fields:
            assert not isinstance(field, models.TextField)
            assert not isinstance(field, models.CharField) or field.max_length <= 100


# ------------------------------------------------------------------ Claude, through the real SDK and a fake transport


def claude(handler, model='claude-opus-5-6', region='us'):
    import httpx2
    return ClaudeModel(model, 'invented-value', region, 60, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))


def reply(text='{"a": 1}', stop='end_turn', status=200, content=None, **usage):
    import httpx2
    body = {'id': 'msg_1', 'type': 'message', 'role': 'assistant', 'model': 'claude-opus-5-6', 'stop_sequence': None,
            'content': content if content is not None else [
                {'type': 'thinking', 'thinking': '', 'signature': 'x'}, {'type': 'text', 'text': text}],
            'stop_reason': stop, 'usage': {'input_tokens': 1000, 'output_tokens': 500, **usage}}
    if status != 200:
        body = {'type': 'error', 'error': {'type': 'x', 'message': 'private text of the mail'}}
    return httpx2.Response(status, json=body)


def test_claude_is_called_without_tools_and_with_the_schema():
    seen = []

    def handler(request):
        seen.append((str(request.url), json.loads(request.content)))
        return reply(cache_read_input_tokens=100)

    got = claude(handler).read(SYSTEM, 'the mail', SCHEMA)
    (url, body), = seen
    assert url == 'https://api.anthropic.com/v1/messages'
    assert set(body) == {'model', 'max_tokens', 'system', 'inference_geo', 'messages', 'output_config'}
    assert body['messages'] == [{'role': 'user', 'content': 'the mail'}] and body['inference_geo'] == 'us'
    assert body['output_config']['format'] == {'type': 'json_schema', 'schema': SCHEMA}
    assert got.data == {'a': 1} and (got.input_tokens, got.output_tokens) == (1100, 500)
    assert got.cost == Decimal('0.015840')  # (1100 x 4 + 500 x 20) / 1,000,000 x 1.1


def test_claude_goes_to_one_address_whatever_the_environment_says(monkeypatch):
    monkeypatch.setenv('ANTHROPIC_BASE_URL', 'https://elsewhere.example.com')
    seen = []
    claude(lambda request: seen.append(request.url.host) or reply()).read('s', 't', SCHEMA)
    assert seen == ['api.anthropic.com']


@pytest.mark.parametrize('given, code, stop, attempt, known_cost', [
    ({'stop': 'refusal'}, 'refusal', False, True, True), ({'stop': 'max_tokens'}, 'cut_off', False, True, True),
    ({'stop': 'schema_enforcement_failed'}, 'schema_failed', False, True, True),
    ({'stop': 'pause_turn'}, 'unexpected_stop', False, True, True),
    ({'text': 'Sure, here'}, 'not_json', False, True, True), ({'content': []}, 'not_json', False, True, True),
    ({'status': 401}, 'key_or_model_refused', True, False, True), ({'status': 404}, 'key_or_model_refused', True, False, True),
    ({'status': 429}, 'rate_limited', True, False, True), ({'status': 400}, 'request_refused', False, False, True),
    ({'status': 402}, 'billing', True, False, True), ({'status': 413}, 'request_not_accepted', False, True, True),
    ({'status': 500}, 'service_unavailable', False, False, False), ({'status': 529}, 'service_unavailable', False, False, False),
])
def test_claude_problems_are_codes_without_text(given, code, stop, attempt, known_cost):
    calls = []
    with pytest.raises(ModelProblem) as caught:
        claude(lambda request: calls.append(1) or reply(**given)).read('s', 't', SCHEMA)
    problem = caught.value
    assert (problem.code, problem.stop, problem.attempt, problem.cost is not None) == (code, stop, attempt, known_cost)
    assert problem.unsure is (code in runner.UNSURE)
    assert str(problem) == code and problem.__cause__ is None and len(calls) == 1
    if 'stop' in given:
        assert problem.cost > 0 and problem.output_tokens == 500


@pytest.mark.parametrize('error, code, attempt', [('ReadTimeout', 'timeout', True), ('ConnectError', 'no_connection', False)])
def test_claude_out_of_reach(error, code, attempt):
    import httpx2

    def handler(request):
        raise getattr(httpx2, error)('private', request=request)

    with pytest.raises(ModelProblem) as caught:
        claude(handler).read('s', 't', SCHEMA)
    assert (caught.value.code, caught.value.attempt, caught.value.cost) == (code, attempt, None)


def test_the_highest_cost_of_a_claude_call_covers_the_real_one():
    model = claude(lambda request: reply())
    text = 'ภาษาไทย ' * 200
    assert model.highest_cost(SYSTEM, text, SCHEMA) > price('claude-opus-5-6', 'us', len(text), MAX_OUTPUT_TOKENS)
    assert set(PRICES) == {'claude-opus-5-6', 'claude-opus-5-5', 'claude-sonnet-5-6', 'claude-haiku-5-5'}
    assert claude_model.price('claude-haiku-5-5', 'global', 1, 0) == Decimal('0.000001')


def test_a_run_builds_the_claude_client_from_the_settings(ready, mail, monkeypatch):
    mail(PLAIN)
    made = []
    monkeypatch.setattr(runner, 'ClaudeModel', lambda *args: made.append(args) or FakeModel())
    runner.run()
    assert made == [('claude-opus-5-6', 'invented-value', 'global', 60)]
    assert MAILBOX in conf.mailboxes()
