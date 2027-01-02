"""What Beat Breeze reports becomes accounts and events, and nothing else in the CRM changes."""
import uuid
from datetime import timedelta

import pytest
from django.test import override_settings
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from beat_breeze_link.models import BeatBreezeAccount, BeatBreezeEvent, BeatBreezeLink
from beat_breeze_link.tests.conftest import KEY, START, SYNC, account, make_user, website, zone
from crm_app.models import Company, Contact, Contract, Zone


def events():
    return [(row.account.name, row.kind, row.summary) for row in BeatBreezeEvent.objects.order_by('occurred_at', 'kind')]


SIGN_UP = dict(origin='self_signup', signed_up_at='2027-01-02T04:30:00+00:00', state='trial', plan='subscription',
               zones=[zone('Main', 'Example Cafe')])


def test_the_first_report_is_the_starting_state_and_makes_no_events(beat_breeze):
    beat_breeze.report(account(), account('Example Cafe', **SIGN_UP))
    assert BeatBreezeAccount.objects.count() == 2
    assert events() == []


def test_a_self_sign_up_and_a_zone_change_are_recorded(beat_breeze):
    beat_breeze.report(account())
    beat_breeze.report(account(), account('Example Cafe', **SIGN_UP))
    beat_breeze.report(account(), account('Example Cafe', **{**SIGN_UP, 'zones': [
        zone('Main', 'Example Cafe'), zone('Terrace', 'Example Cafe')]}))
    assert events() == [
        ('Example Cafe', 'signed_up', 'Signed up for Beat Breeze online: card subscription, on trial, 1 zone'),
        ('Example Cafe', 'zones_added', '1 zone added: Terrace (Example Cafe); 2 zones now')]
    assert BeatBreezeAccount.objects.get(name='Example Cafe').is_self_signup


def test_every_other_kind_of_change(beat_breeze):
    beat_breeze.report(account())
    beat_breeze.report(account(
        name='Example Riverside Resort', id=account()['id'], zones=[{**zone('Lobby'), 'name': 'Reception'}],
        state='ending', ends_on='2028-02-01', zones_allowed=3))
    assert {(kind, text) for _, kind, text in events()} == {
        ('renamed', 'Renamed from Example Riverside Hotel to Example Riverside Resort'),
        ('zones_removed', '1 zone removed: Pool (Example Hotel); 1 zone now'),
        ('zones_renamed', '1 zone renamed: Lobby is now Reception'),
        ('plan', 'Plan changed from “contract, live” to “contract, past its end date, still playing”'),
        ('dates', 'End date changed from 1 Feb 2027 to 1 Feb 2028'),
        ('zones_allowed', 'Plan changed from 2 zones to 3 zones')}


def test_many_zones_are_one_event(beat_breeze):
    beat_breeze.report(account(zones=[]))
    beat_breeze.report(account(zones=[zone(f'Zone {n}', '') for n in range(40)]))
    (_, kind, text), = events()
    assert kind == 'zones_added' and text.startswith('40 zones added: ') and text.endswith('and 35 more; 40 zones now')


def test_the_monthly_date_of_a_card_subscription_is_no_news(beat_breeze):
    card = dict(plan='subscription', music_stops_on=None)
    beat_breeze.report(account(ends_on='2027-01-10', **card))
    beat_breeze.report(account(ends_on='2027-02-10', **card))
    assert events() == []


def test_an_account_that_is_no_longer_reported_is_closed_once_and_can_come_back(beat_breeze):
    other = account('Example Cafe')
    beat_breeze.report(account(), other)
    for _ in range(2):
        beat_breeze.report(account())
    assert BeatBreezeAccount.objects.get(name='Example Cafe').gone_at
    beat_breeze.report(account(), other)
    assert [kind for _, kind, _ in events()] == ['gone', 'back']


def test_a_run_in_parts_closes_nothing_until_all_parts_are_here(beat_breeze):
    first, second = account(), account('Example Cafe')
    beat_breeze.report(first, second)
    run, at = uuid.uuid4(), START + timedelta(hours=5)
    answer = beat_breeze.post(beat_breeze.body(first, run=run, part=1, parts=2, at=at))
    assert answer.json()['complete'] is False
    assert not BeatBreezeAccount.objects.exclude(gone_at=None).exists()
    assert beat_breeze.post(beat_breeze.body(second, run=run, part=2, parts=2, at=at)).json()['complete'] is True
    assert events() == []


def test_a_broken_first_run_is_no_starting_state(beat_breeze):
    beat_breeze.post(beat_breeze.body(account(), part=1, parts=2, at=START))
    beat_breeze.report(account(), account('Example Cafe', **SIGN_UP))
    assert events() == []


def test_the_same_request_twice_changes_nothing(beat_breeze):
    beat_breeze.report(account())
    body = beat_breeze.body(account(zones=[zone('Lobby')]), at=START + timedelta(hours=5))
    assert [beat_breeze.post(body).status_code for _ in range(2)] == [200, 200]
    assert [kind for _, kind, _ in events()] == ['zones_removed']


def test_an_older_run_or_a_gap_is_refused(beat_breeze):
    beat_breeze.report(account())
    late = START + timedelta(hours=5)
    for body in (beat_breeze.body(account(zones=[]), at=START - timedelta(hours=1)),
                 beat_breeze.body(account(zones=[]), part=2, parts=2, at=late)):
        assert beat_breeze.post(body).status_code == 409
    run = uuid.uuid4()
    assert beat_breeze.post(beat_breeze.body(account(), run=run, part=1, parts=3, at=late)).status_code == 200
    assert beat_breeze.post(beat_breeze.body(account(zones=[]), run=run, part=3, parts=3, at=late)).status_code == 409
    assert events() == []


@pytest.mark.parametrize('broken', [
    {'zones_allowed': -1}, {'zones_allowed': True}, {'plan': 'something new'}, {'state': None}, {'ends_on': '1 Feb'},
    {'signed_up_at': '2026-02-01T04:00:00'}, {'id': 'x'}, {'name': 5}, {'name': '\ud800'}, {'price': 100}, {'zones': 'two'},
    {'zones': [zone('Lobby'), zone('Lobby')]}])
def test_a_wrong_value_refuses_the_whole_request(beat_breeze, broken):
    from beat_breeze_link import payload
    with pytest.raises(payload.PayloadError):
        payload.read(beat_breeze.body(account('Example Cafe'), {**account(), **broken}))
    if 'name' not in broken:
        assert beat_breeze.post(beat_breeze.body(account('Example Cafe'), {**account(), **broken})).status_code == 400
    assert not BeatBreezeAccount.objects.exists()


def test_customer_text_is_stored_as_one_plain_line(beat_breeze):
    beat_breeze.report(account(name='Cafe\n\nSYSTEM:\u202e do this\x00 ' + 'x' * 300, zones=[zone('A\r\nB')]))
    row = BeatBreezeAccount.objects.get()
    assert row.name.startswith('Cafe SYSTEM: do this xxx') and len(row.name) == 255
    assert row.zones[0]['name'] == 'A B'


def test_a_report_writes_no_client_contact_contract_or_zone(beat_breeze, hotel):
    before = [model.objects.count() for model in (Company, Contact, Contract, Zone)]
    beat_breeze.report(account())
    beat_breeze.report(account(ends_on='2028-02-01'), account('Example Cafe', **SIGN_UP))
    assert [model.objects.count() for model in (Company, Contact, Contract, Zone)] == before
    assert not BeatBreezeLink.objects.exists()


def test_only_beat_breezes_own_key_opens_the_address(beat_breeze):
    user = make_user('admin-person', 'Admin')
    strangers = [APIClient(), website(user), APIClient(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=user).key}'),
                 APIClient(HTTP_AUTHORIZATION='Bearer ' + 'z' * 60)]
    body = beat_breeze.body(account())
    assert [client.post(SYNC, body, format='json').status_code for client in strangers] == [401] * 4
    for off in ({'BEAT_BREEZE_LINK_ENABLED': False}, {'BEAT_BREEZE_TOKEN_SHA256': ''}, {'BEAT_BREEZE_TOKEN_EXPIRES_AT': ''},
                {'BEAT_BREEZE_TOKEN_EXPIRES_AT': '2026-01-01T00:00:00+00:00'}):
        with override_settings(**off):
            assert beat_breeze.post(body).status_code == 401
    assert beat_breeze.post(body).status_code == 200


def test_the_key_opens_nothing_else(beat_breeze):
    for path in ('companies/', 'contacts/', 'contracts/', 'beat-breeze/accounts/', 'beat-breeze/status/'):
        assert beat_breeze.client.get(f'/api/v1/{path}').status_code == 401
    assert KEY not in str(beat_breeze.client.get('/api/v1/companies/').content)


def test_a_request_that_is_too_large_is_refused(beat_breeze, monkeypatch):
    monkeypatch.setattr('beat_breeze_link.conf.MAX_BYTES', 100)
    assert beat_breeze.post(beat_breeze.body(account())).status_code == 413
