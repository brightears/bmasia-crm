"""The Owner role reads the totals of the sales overview and its own account, and nothing else."""
import hashlib
import re
import uuid
from datetime import date

import pytest
from django.http import HttpResponse
from django.shortcuts import resolve_url
from django.test import override_settings
from django.urls import Resolver404, get_resolver, path, resolve
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.test import APIClient
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.tokens import RefreshToken

from bmasia_crm.urls import urlpatterns as crm_urls
from crm_app.models import EmailLog, EmailTemplate, Opportunity, Ticket, User
from crm_app.read_only_role import OWNER_MAY, ReadOnlyOwnerMixin
from crm_app.tests.factories import CompanyFactory, ContractFactory, UserFactory

pytestmark = pytest.mark.django_db

# What the Owner may use, written out again: a route added to OWNER_MAY has to be added here too.
MAY = {
    'auth_login': {'POST'}, 'auth_refresh': {'POST'}, 'auth_logout': {'POST'},
    'jwt_token_obtain_pair': {'POST'}, 'jwt_token_refresh': {'POST'}, 'jwt_token_verify': {'POST'},
    'user-me': {'GET', 'PATCH'}, 'user-change-password': {'POST'}, 'user-upload-avatar': {'POST'},
    'sales-overview': {'GET'},
}
# Pages that answer anybody, signed in or not. They hold no records
# (test_the_public_pages_show_an_owner_no_client_data).
PUBLIC = {'healthz', 'crm_app.health.healthz', 'email_tracking_pixel',
          'admin:login', 'rest_framework:login', 'rest_framework:logout'}
METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')
PASSWORD = 'first-pass-1'


def _jwt(user):
    return APIClient(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')


def _token(user):
    return APIClient(HTTP_AUTHORIZATION=f'Token {Token.objects.get_or_create(user=user)[0].key}')


def _session(user):
    client = APIClient()
    client.force_login(user)
    return client


@pytest.fixture
def owner():
    user = UserFactory(role='Owner')
    user.set_password(PASSWORD)
    user.save()
    return user


@pytest.fixture
def deal():
    return Opportunity.objects.create(company=CompanyFactory(), name='Example deal', stage='Contacted')


# --- every address the server has -------------------------------------------------------------

_SAMPLES = {'uuid': str(uuid.uuid4()), 'int': '1', 'str': 'example', 'slug': 'example', 'path': 'example',
            'drf_format_suffix': '.json'}


def _sample_for(group):
    return next((sample for sample in (*_SAMPLES.values(), 'crm_app') if re.fullmatch(group[1], sample)), group[0])


def _routes(patterns, prefix=''):
    """(address, pattern) for every route, with made-up ids in the address."""
    for pattern in patterns:
        part = str(pattern.pattern)
        if hasattr(pattern.pattern, '_route'):
            part = re.sub(r'<(?:(\w+):)?\w+>', lambda m: _SAMPLES.get(m[1] or 'str', 'example'), part)
        else:
            part = part.replace(r'\.(?P<format>[a-z0-9]+)/?', '.json')
            part = re.sub(r'\(\?P<\w+>((?:[^()\[\]]|\[[^\]]*\])*)\)', _sample_for, part)
            part = part.lstrip('^').replace('\\Z', '').rstrip('$').replace('/?', '/').replace('\\', '')
        if hasattr(pattern, 'url_patterns'):
            yield from _routes(pattern.url_patterns, prefix + part)
        else:
            yield '/' + prefix + part, pattern


def _all_routes():
    found, unreachable = [], []
    for address, pattern in _routes(get_resolver().url_patterns):
        try:
            match = resolve(address)
        except Resolver404:
            match = None
        if match is None or match.func is not pattern.callback:
            unreachable.append(address)
            continue
        found.append((address, match))
    assert unreachable == []  # the walk must really arrive at each route
    assert len(found) > 300
    return found


@pytest.mark.parametrize('sign_in', [_jwt, _token, _session])
def test_every_route_outside_the_list_refuses_the_owner(owner, deal, sign_in):
    """A new endpoint is refused without anybody having to think of it.

    Routes that ask nobody to sign in cannot tell an Owner from a stranger. They pass only when
    they treat both alike, and one that answers at all has to be in ``PUBLIC``.
    """
    client = sign_in(owner)
    client.raise_request_exception = False
    answered = []
    for address, match in _all_routes():
        for method in METHODS:
            if method in MAY.get(match.view_name, ()) and sign_in is not _token:
                continue
            response = getattr(client, method.lower())(address, {}, format='json')
            if response.status_code == 403:
                continue
            stranger = getattr(APIClient(), method.lower())(address, {}, format='json').status_code
            if response.status_code != stranger or (stranger < 300 and match.view_name not in PUBLIC):
                answered.append(f'{method} {address} ({match.view_name}): {response.status_code}')
    assert answered == []


def test_the_list_is_the_one_written_here():
    assert {name: set(methods) for name, methods in OWNER_MAY.items()} == MAY
    names = {match.view_name for _address, match in _all_routes()}
    assert set(MAY) <= names


def test_no_address_gives_an_owner_an_api_token(owner):
    client = APIClient()
    client.raise_request_exception = False
    refused = 0
    for address, _match in _all_routes():
        response = client.post(address, {'username': owner.username, 'password': PASSWORD}, format='json')
        refused += response.status_code == 403
    assert not Token.objects.filter(user=owner).exists()
    assert client.post(resolve_url('api_token_auth'),
                       {'username': owner.username, 'password': PASSWORD}).status_code == 403


def test_other_roles_still_get_an_api_token():
    user = UserFactory(role='Sales')
    user.set_password(PASSWORD)
    user.save()
    response = APIClient().post(resolve_url('api_token_auth'), {'username': user.username, 'password': PASSWORD})
    assert response.status_code == 200 and response.json()['token'] == Token.objects.get(user=user).key


@pytest.mark.parametrize('sign_in', [_jwt, _token, _session])
def test_the_public_pages_show_an_owner_no_client_data(owner, sign_in):
    contract = _client_contract()
    log = EmailLog.objects.create(company=contract.company, contract=contract, to_email='zz-guest@example.test',
                                  subject='Zz-subject', body_text='Zz-body', from_email='crm@example.test')
    pixel = resolve_url('email_tracking_pixel', log.tracking_token)
    client = sign_in(owner)
    images = [client.get(pixel), client.get(resolve_url('email_tracking_pixel', 'no-such-message'))]
    if sign_in is _session:  # a browser session is held to the list on every page
        assert [image.status_code for image in images] == [403, 403]
    else:
        assert [image.status_code for image in images] == [200, 200]
        assert images[0]['Content-Type'].startswith('image/')
        assert images[0].content == images[1].content and len(images[0].content) < 200
        log.refresh_from_db()
        assert log.opened_at  # it was this client's message the page found
    pages = [client.get(resolve_url('rest_framework:login')), client.post(resolve_url('rest_framework:logout'))]
    assert pages[0].status_code == 200 and b'name="password"' in pages[0].content
    assert pages[1].status_code in (200, 302)
    for response in (*images, *pages):
        text = response.content.decode('latin-1').lower() + str(dict(response.items())).lower()
        assert 'zz-' not in text
        assert contract.contract_number.lower() not in text


class _NewEndpoint(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({'deals': ['Example deal']})


def _new_page(request):
    return HttpResponse('Example deal')


urlpatterns = [
    path('api/v1/brand-new/', _NewEndpoint.as_view(), name='brand-new'),
    path('brand-new-page/', _new_page, name='brand-new-page'),
    *crm_urls,
]


@override_settings(ROOT_URLCONF=__name__)
def test_a_new_endpoint_is_refused_until_it_is_listed(owner):
    assert _jwt(owner).get('/api/v1/brand-new/').status_code == 403
    assert _session(owner).get('/api/v1/brand-new/').status_code == 403
    assert _session(owner).get('/brand-new-page/').status_code == 403
    admin = UserFactory(role='Admin')
    assert _jwt(admin).get('/api/v1/brand-new/').status_code == 200
    assert _session(admin).get('/brand-new-page/').status_code == 200


# --- what is left ------------------------------------------------------------------------------

@pytest.mark.parametrize('address', [
    '/api/v1/opportunities/', '/api/v1/opportunities/{deal}/', '/api/v1/companies/', '/api/v1/contacts/',
    '/api/v1/contracts/', '/api/v1/quotes/', '/api/v1/invoices/', '/api/v1/tasks/', '/api/v1/tickets/',
    '/api/v1/users/', '/api/v1/users/{owner}/', '/api/v1/sales-overview/deals/', '/api/v1/dashboard/stats/',
])
def test_the_records_are_closed_to_an_owner(owner, deal, address):
    response = _jwt(owner).get(address.format(deal=deal.pk, owner=owner.pk))
    assert response.status_code == 403
    assert 'Example deal' not in response.content.decode()


@pytest.mark.parametrize('sign_in', [_jwt, _session])
def test_an_owner_reads_the_totals_and_changes_nothing(owner, deal, sign_in):
    client = sign_in(owner)
    assert client.get('/api/v1/sales-overview/').status_code == 200
    for method, address, body in [
        ('patch', f'/api/v1/opportunities/{deal.pk}/', {'stage': 'Won'}),
        ('delete', f'/api/v1/opportunities/{deal.pk}/', {}),
        ('post', '/api/v1/tasks/', {'title': 'New'}),
        ('patch', f'/api/v1/users/{owner.pk}/', {'role': 'Admin'}),
    ]:
        assert getattr(client, method)(address, body, format='json').status_code == 403, (method, address)
    deal.refresh_from_db()
    assert deal.stage == 'Contacted'


def test_an_owner_keeps_their_own_account_but_not_their_role(owner):
    client = _jwt(owner)
    mine = client.get('/api/v1/users/me/')
    assert mine.status_code == 200 and mine.json()['username'] == owner.username
    assert client.patch('/api/v1/users/me/', {'first_name': 'Alex', 'role': 'Admin'}, format='json').status_code == 200
    changed = client.post('/api/v1/users/change_password/',
                          {'old_password': PASSWORD, 'new_password': 'second-pass-2'}, format='json')
    assert changed.status_code == 200, changed.content
    owner.refresh_from_db()
    assert (owner.first_name, owner.role) == ('Alex', 'Owner')
    signed_in = APIClient().post('/api/v1/auth/login/', {'username': owner.username, 'password': 'second-pass-2'},
                                 format='json')
    assert signed_in.status_code == 200, signed_in.content
    assert client.post('/api/v1/auth/logout/', {}, format='json').status_code == 200


def test_the_mcp_endpoint_refuses_an_owner(owner):
    token = Token.objects.create(user=owner)
    call = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}
    for client, address, status in [
        (APIClient(HTTP_AUTHORIZATION=f'Token {token.key}'), '/mcp/', 403),
        (APIClient(), f'/mcp/?token={token.key}', 403),
        (_jwt(owner), '/mcp/', 401),  # the endpoint knows no website sign-in, whoever it is
    ]:
        response = client.post(address, call, format='json', HTTP_ACCEPT='application/json, text/event-stream')
        assert response.status_code == status, response.content


# --- the renewal book: contracts with client names and values, and its own list of sign-in classes ---

RENEWAL_BOOK = '/api/v1/contracts/renewal-book/?year=2026&month=10'


def _client_contract():
    return ContractFactory(company=CompanyFactory(name='Zz-client'), contract_number='ZZ-2026-1', value=4321,
                           start_date=date(2025, 10, 16), end_date=date(2026, 10, 15))


@pytest.mark.parametrize('sign_in', [_jwt, _token, _session])
def test_the_renewal_book_is_closed_to_an_owner(owner, sign_in):
    _client_contract()
    response = sign_in(owner).get(RENEWAL_BOOK)
    assert response.status_code == 403, response.content
    assert 'Zz-client' not in response.content.decode()


@pytest.mark.parametrize('sign_in', [_jwt, _token, _session])
@pytest.mark.parametrize('role', ['Admin', 'Sales', 'Finance'])
def test_the_renewal_book_still_answers_other_roles(role, sign_in):
    _client_contract()
    response = sign_in(UserFactory(role=role)).get(RENEWAL_BOOK)
    assert response.status_code == 200, response.content
    assert 'Zz-client' in response.content.decode()


def test_the_renewal_book_still_answers_the_renewal_agent(settings):
    _client_contract()
    bearer = 'invented-renewal-agent-value'
    settings.RENE_RENEWAL_BOOK_TOKEN_SHA256 = hashlib.sha256(bearer.encode()).hexdigest()
    settings.RENE_RENEWAL_BOOK_TOKEN_EXPIRES_AT = '2099-01-01T00:00:00Z'
    response = APIClient(HTTP_AUTHORIZATION=f'Bearer {bearer}').get(RENEWAL_BOOK)
    assert response.status_code == 200, response.content
    assert 'Zz-client' in response.content.decode()
    assert APIClient(HTTP_AUTHORIZATION=f'Bearer {bearer}-other').get(RENEWAL_BOOK).status_code == 401


# --- the other roles, and the account itself ----------------------------------------------------

@pytest.mark.parametrize('role', ['Sales', 'Finance', 'Tech', 'Music', 'Admin'])
def test_no_other_role_is_affected(role, deal):
    user = UserFactory(role=role)
    Opportunity.objects.filter(pk=deal.pk).update(owner=user)
    for client in (_jwt(user), _token(user)):
        assert client.get(f'/api/v1/opportunities/{deal.pk}/').status_code == 200
        response = client.patch(f'/api/v1/opportunities/{deal.pk}/', {'notes': 'seen'}, format='json')
        assert response.status_code == 200, response.content


def test_tickets_and_templates_have_no_owner_team():
    teams = [value for value, _ in User.TEAM_CHOICES]
    assert teams == ['Sales', 'Finance', 'Tech', 'Music', 'Admin']
    for model, field in ((Ticket, 'assigned_team'), (EmailTemplate, 'department')):
        assert [value for value, _ in model._meta.get_field(field).flatchoices] == teams


def test_every_user_sign_in_on_the_api_carries_the_rule():
    """A view with its own authentication classes must use the CRM's."""
    standard = (JWTAuthentication, SessionAuthentication, TokenAuthentication)
    checked, open_doors = 0, []
    for _address, pattern in _routes(get_resolver().url_patterns):
        view = getattr(pattern.callback, 'cls', None) or getattr(pattern.callback, 'view_class', None)
        if view is None or not hasattr(view, 'authentication_classes'):
            continue
        checked += 1
        initkwargs = getattr(pattern.callback, 'initkwargs', None) or getattr(
            pattern.callback, 'view_initkwargs', None) or {}
        classes = initkwargs.get('authentication_classes', view.authentication_classes)
        if any(issubclass(c, standard) and not issubclass(c, ReadOnlyOwnerMixin) for c in classes):
            open_doors.append(pattern.name or str(pattern.pattern))
    assert checked > 100
    assert open_doors == []


def test_becoming_an_owner_takes_the_admin_flags_away():
    user = UserFactory(role='Admin', is_staff=True, is_superuser=True)
    user.role = 'Owner'
    user.save(update_fields=['role'])
    user.refresh_from_db()
    assert (user.role, user.is_staff, user.is_superuser) == ('Owner', False, False)
    user.is_staff = user.is_superuser = True
    user.save()
    user.refresh_from_db()
    assert (user.is_staff, user.is_superuser) == (False, False)


@pytest.mark.parametrize('role,refused', [('Owner', True), ('Admin', False)])
def test_an_owner_with_leftover_admin_flags_cannot_use_the_admin_site(role, refused, deal):
    user = UserFactory(role=role)
    client = _session(user)
    User.objects.filter(pk=user.pk).update(is_staff=True, is_superuser=True)  # past User.save, while signed in
    pages = [resolve_url('admin:index'), resolve_url('admin:crm_app_opportunity_change', deal.pk)]
    pages += [resolve_url(name, *args) for name, args in _admin_view_routes()]
    for page in pages:
        assert (client.get(page).status_code == 403) is refused, page
    client.post(resolve_url('admin:crm_app_opportunity_delete', deal.pk), {'post': 'yes'})
    assert Opportunity.objects.filter(pk=deal.pk).exists() is refused
    assert client.post(resolve_url('admin:logout')).status_code == 200


def _admin_view_routes():
    """The staff-only pages outside the admin site (crm_app/admin_views.py), with made-up arguments."""
    found = []
    for _address, pattern in _routes(get_resolver().url_patterns):
        if getattr(pattern.callback, '__module__', '') == 'crm_app.admin_views':
            found.append((pattern.callback, [uuid.uuid4() for _ in pattern.pattern.converters]))
    assert len(found) >= 5
    return found
