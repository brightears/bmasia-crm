"""Shared fixtures. Invented clients and people only."""
import hashlib
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from beat_breeze_link import conf
from case_routing.models import CaseRoutingRule
from crm_app.models import Company, Contract

KEY = 'synthetic_beat_breeze_' + 'k' * 40
TODAY = date(2027, 1, 2)
START = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
SYNC = '/api/v1/beat-breeze/sync/'


@pytest.fixture(autouse=True)
def link_on(db, monkeypatch):
    monkeypatch.setattr('beat_breeze_link.compare.business_today', lambda: TODAY)
    with override_settings(BEAT_BREEZE_LINK_ENABLED=True, BEAT_BREEZE_TOKEN_EXPIRES_AT='never',
                           BEAT_BREEZE_TOKEN_SHA256=hashlib.sha256(KEY.encode()).hexdigest(),
                           AGENT_INBOX_AGENT_USERNAMES=['renewals-agent', 'link-agent'],
                           CASE_LINK_BASE_URL='https://crm.example'):
        yield


def zone(name, location='Example Hotel'):
    return {'id': str(uuid.uuid5(uuid.NAMESPACE_URL, location + name)), 'name': name, 'location': location}


def account(name='Example Riverside Hotel', **fields):
    row = {'id': str(uuid.uuid5(uuid.NAMESPACE_URL, name)), 'name': name, 'origin': 'staff_created', 'country': 'Thailand',
           'owner_name': 'Ann Example', 'owner_email': 'ann@hotel.example', 'signed_up_at': '2026-02-01T04:00:00+00:00',
           'state': 'live', 'plan': 'contract', 'starts_on': '2026-02-01', 'ends_on': '2027-02-01',
           'music_stops_on': '2027-02-08', 'renews': False, 'zones_allowed': 2, 'zones': [zone('Lobby'), zone('Pool')]}
    return {**row, **fields}


class BeatBreeze:
    """Sends reports the way Beat Breeze does, an hour apart."""

    def __init__(self):
        self.runs = 0
        self.client = APIClient(HTTP_AUTHORIZATION=f'Bearer {KEY}')

    def body(self, *accounts, part=1, parts=1, run=None, at=None):
        return {'schema': conf.SCHEMA, 'accounts': list(accounts), 'run': {
            'id': str(run or uuid.uuid4()), 'part': part, 'parts': parts,
            'generated_at': (at or START + timedelta(hours=self.runs)).isoformat()}}

    def post(self, body):
        return self.client.post(SYNC, body, format='json')

    def report(self, *accounts):
        self.runs += 1
        response = self.post(self.body(*accounts))
        assert response.status_code == 200, response.content
        return {row['id']: row['crm'] for row in response.json()['accounts']}


@pytest.fixture
def beat_breeze():
    return BeatBreeze()


def make_user(username, role='Sales'):
    return get_user_model().objects.create_user(
        username=username, email=f'{username}@office.example', password='test-only-password', role=role)


def website(user):
    return APIClient(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')


@pytest.fixture
def person():
    return website(make_user('renewals-person'))


@pytest.fixture
def hotel():
    return Company.objects.create(name='Example Riverside Hotel', contracted_product='beatbreeze', contracted_zone_count=2)


def contract(company, number, end, status='Active', start=None, **fields):
    return Contract.objects.create(
        company=company, contract_number=number, status=status, end_date=end, value=100,
        start_date=start or (end or TODAY) - timedelta(days=364), service_type=fields.pop('service_type', 'beat_breeze_yearly'),
        **fields)


@pytest.fixture
def cases_on():
    """Rules as an administrator keeps them: renewals to an agent with a person behind, sign-ups to somebody else."""
    people = {name: make_user(name, 'Admin') for name in ('link-agent', 'renewals-agent', 'renewals-lead', 'general-manager')}
    own = Company.objects.create(name='Our Own Company')
    CaseRoutingRule.objects.create(name='Renewals', topic='renewal', agent=people['renewals-agent'], person=people['renewals-lead'])
    CaseRoutingRule.objects.create(name='Sign-ups', topic='self_signup', person=people['general-manager'])
    CaseRoutingRule.objects.create(name='Unclear', topic='unclear', person=people['general-manager'])
    with override_settings(CASE_ROUTING_ENABLED=True, BEAT_BREEZE_CASES_ENABLED=True,
                           BEAT_BREEZE_CASE_USERNAME='link-agent', BEAT_BREEZE_OWN_COMPANY_ID=str(own.pk)):
        yield people
