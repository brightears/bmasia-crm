"""Every route that sets a password applies AUTH_PASSWORD_VALIDATORS and says what is wrong.

Existing passwords, sign-in and tokens are not touched by the rules. All data is invented.
"""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

pytestmark = pytest.mark.django_db

User = get_user_model()
USERS = '/api/v1/users/'
OLD = 'current-pass-4521'
GOOD = 'violet-harbour-4521'

# weak password: a piece of Django's own explanation
WEAK = {
    'password1': 'too common',
    '48213097': 'entirely numeric',
    'rivercrest77': 'too similar to the username',
}


@pytest.fixture
def admin():
    return User.objects.create_user(username='pw-admin', email='pw-admin@example.test', password=OLD,
                                    role='Admin', is_staff=True)


@pytest.fixture
def person():
    return User.objects.create_user(username='rivercrest77', email='person@example.test', password=OLD, role='Sales')


def client_for(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION='Bearer ' + str(RefreshToken.for_user(user).access_token))
    return client


def assert_refused(response, field, reason):
    assert response.status_code == 400, response.content
    # One entry holding every reason: the form shows the first entry under the field.
    messages = response.json()[field]
    assert len(messages) == 1 and reason in messages[0], messages


@pytest.mark.parametrize('password,reason', WEAK.items())
def test_a_new_user_needs_a_strong_password(admin, password, reason):
    response = client_for(admin).post(USERS, {
        'username': 'rivercrest77', 'email': 'new@example.test', 'role': 'Sales', 'password': password}, format='json')
    assert_refused(response, 'password', reason)
    assert not User.objects.filter(username='rivercrest77').exists()


def test_a_new_user_with_a_strong_password_is_created(admin):
    response = client_for(admin).post(USERS, {
        'username': 'rivercrest77', 'email': 'new@example.test', 'role': 'Sales', 'password': GOOD}, format='json')
    assert response.status_code == 201, response.content
    assert User.objects.get(username='rivercrest77').check_password(GOOD)


@pytest.mark.parametrize('password,reason', WEAK.items())
def test_an_admin_reset_needs_a_strong_password(admin, person, password, reason):
    response = client_for(admin).patch(f'{USERS}{person.pk}/', {'password': password}, format='json')
    assert_refused(response, 'password', reason)
    person.refresh_from_db()
    assert person.check_password(OLD)


def test_the_password_is_compared_with_the_details_saved_in_the_same_request(admin, person):
    response = client_for(admin).patch(
        f'{USERS}{person.pk}/', {'first_name': 'Marigold', 'password': 'marigold1'}, format='json')
    assert_refused(response, 'password', 'too similar to the first name')
    person.refresh_from_db()
    assert (person.first_name, person.check_password(OLD)) == ('', True)


def test_an_admin_reset_with_a_strong_password_works(admin, person):
    response = client_for(admin).patch(f'{USERS}{person.pk}/', {'password': GOOD}, format='json')
    assert response.status_code == 200, response.content
    person.refresh_from_db()
    assert person.check_password(GOOD)


@pytest.mark.parametrize('password,reason', WEAK.items())
def test_changing_the_own_password_needs_a_strong_one(person, password, reason):
    client = client_for(person)
    profile = client.patch(f'{USERS}me/', {'password': password, 'current_password': OLD}, format='json')
    assert_refused(profile, 'password', reason)
    change = client.post(f'{USERS}change_password/', {'old_password': OLD, 'new_password': password}, format='json')
    assert_refused(change, 'new_password', reason)
    assert reason in change.json()['error']  # the profile page shows this text
    person.refresh_from_db()
    assert person.check_password(OLD)


def test_a_password_that_is_not_text_is_refused(person):
    response = client_for(person).post(
        f'{USERS}change_password/', {'old_password': OLD, 'new_password': 4821309745}, format='json')
    assert response.status_code == 400
    person.refresh_from_db()
    assert person.check_password(OLD)


def test_changing_the_own_password_to_a_strong_one_works(person):
    response = client_for(person).post(
        f'{USERS}change_password/', {'old_password': OLD, 'new_password': GOOD}, format='json')
    assert response.status_code == 200, response.content
    person.refresh_from_db()
    assert person.check_password(GOOD)


def test_an_existing_weak_password_and_its_token_keep_working(admin):
    agent = User.objects.create_user(username='rivercrest77', email='agent@example.test', password='password1',
                                     role='Admin')
    token = Token.objects.create(user=agent)
    signed_in = APIClient().post('/api/v1/auth/login/', {'username': 'rivercrest77', 'password': 'password1'},
                                 format='json')
    assert signed_in.status_code == 200, signed_in.content
    by_token = APIClient()
    by_token.credentials(HTTP_AUTHORIZATION='Token ' + token.key)
    assert by_token.get(f'{USERS}me/').status_code == 200
    assert by_token.patch(f'{USERS}me/', {'department': 'Desk'}, format='json').status_code == 200
    # An admin editing something else does not have to choose a new password.
    edited = client_for(admin).patch(f'{USERS}{agent.pk}/', {'department': 'Desk 2'}, format='json')
    assert edited.status_code == 200, edited.content
    agent.refresh_from_db()
    assert agent.check_password('password1') and Token.objects.filter(key=token.key).exists()
