"""Shared fixtures. Invented people and companies only; roles stand in for the real names."""
import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings

from case_routing.models import CaseRoutingRule
from case_routing.services import CaseSource, open_or_update_case


@pytest.fixture(autouse=True)
def database(db):
    pass


@pytest.fixture(autouse=True)
def both_switches_on():
    """The tests of the off state turn them off again."""
    with override_settings(CASE_ROUTING_ENABLED=True, CASE_NOTIFICATIONS_ENABLED=True,
                           CASE_NOTIFICATION_ALLOWED_DOMAINS=['office.example'],
                           CASE_LINK_BASE_URL='https://crm.example',
                           AGENT_INBOX_AGENT_USERNAMES=['music-agent', 'renewals-agent']):
        yield


@pytest.fixture(autouse=True)
def clear_mcp_request_context():
    from mcp_server.djangomcp import django_request_ctx
    token = django_request_ctx.set(None)
    yield
    django_request_ctx.reset(token)


def make_user(username, role='Admin', **extra):
    return get_user_model().objects.create_user(
        username=username, email=extra.pop('email', f'{username}@office.example'),
        password='test-only-password', role=role, first_name=username.split('-')[0].title(), **extra)


@pytest.fixture
def staff():
    """Every account has the Admin role, as in production: nothing may depend on the role."""
    names = ('tech-person', 'operations-person', 'renewals-person', 'finance-person',
             'music-agent', 'renewals-agent', 'mail-reader')
    return {name: make_user(name) for name in names}


@pytest.fixture
def company():
    from crm_app.models import Company
    return Company.objects.create(name='Example Riverside Hotel', billing_entity='BMAsia Limited')


@pytest.fixture
def group_hotel():
    """A hotel of the group whose cases all go to one place."""
    from crm_app.models import Company
    group = Company.objects.create(name='Example Holiday Group', billing_entity='BMAsia Limited')
    return Company.objects.create(name='Example Holiday Beach', billing_entity='BMAsia Limited', parent_company=group)


@pytest.fixture
def rules(staff, group_hotel):
    def rule(name, **fields):
        return CaseRoutingRule.objects.create(name=name, **fields)
    return {
        'technical': rule('Technical', topic='technical', person=staff['tech-person']),
        'music': rule('Music', topic='music_design', agent=staff['music-agent'], person=staff['operations-person'],
                      tell_person=False),
        'renewal': rule('Renewals', topic='renewal', agent=staff['renewals-agent'],
                        person=staff['renewals-person']),
        'finance': rule('Finance', topic='finance', person=staff['finance-person']),
        'group': rule('Holiday group', company=group_hotel.parent_company, agent=staff['music-agent'],
                      person=staff['operations-person'], team='Music', tell_person=False),
        'unclear': rule('Unclear', topic='unclear', person=staff['operations-person']),
    }


@pytest.fixture
def open_case(staff, rules, company):
    count = iter(range(1, 1000))

    def make(topic='technical', **fields):
        n = next(count)
        fields.setdefault('company', company)
        fields.setdefault('actor', staff['mail-reader'])
        fields.setdefault('subject', f'Lobby is silent {n}')
        fields.setdefault('summary', 'The hotel writes that there is no music.')
        fields.setdefault('source', CaseSource('gmail', f'<message-{n}@mail.example>', quote='No music since 8'))
        return open_or_update_case(topic=topic, **fields)
    return make


class FakeRequest:
    META = {}

    def __init__(self, user):
        self.user, self.auth = user, None


@pytest.fixture
def as_agent():
    """Call an MCP tool as an account: as_agent(user, tool, **arguments) -> parsed reply."""
    import json

    from mcp_server.djangomcp import django_request_ctx

    def call(user, tool, **arguments):
        token = django_request_ctx.set(FakeRequest(user))
        try:
            return json.loads(tool(**arguments))
        finally:
            django_request_ctx.reset(token)
    return call
