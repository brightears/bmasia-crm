"""Creating a help category answers a taken name with a reason, never a server error. Invented data."""
import pytest
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from crm_app.models import KBCategory, User

URL = '/api/v1/kb/categories/'


@pytest.fixture
def client(db):
    admin = User.objects.create_user(username='kb-admin', password='test-only-password', role='Admin', is_staff=True)
    client = APIClient(raise_request_exception=False)
    client.credentials(HTTP_AUTHORIZATION='Bearer ' + str(RefreshToken.for_user(admin).access_token))
    return client


@pytest.mark.parametrize('name', ['Player setup', 'player SETUP', '  Player setup '])
def test_an_existing_name_is_refused_with_a_reason(client, name):
    KBCategory.objects.create(name='Player setup')
    response = client.post(URL, {'name': name}, format='json')
    assert response.status_code == 400, response.content
    assert response.json() == {'name': ['A category named "Player setup" already exists. Choose another name.']}
    assert KBCategory.objects.count() == 1


def test_an_existing_name_is_refused_under_another_parent_too(client):
    KBCategory.objects.create(name='Player setup')
    parent = KBCategory.objects.create(name='Hardware')
    response = client.post(URL, {'name': 'Player setup', 'parent': str(parent.pk)}, format='json')
    assert response.status_code == 400 and 'already exists' in response.json()['name'][0]


def test_a_different_name_with_the_same_slug_is_accepted(client):
    KBCategory.objects.create(name='Set up')
    response = client.post(URL, {'name': 'Set-up'}, format='json')
    assert response.status_code == 201, response.content
    assert response.json()['slug'] == 'set-up-2'


def test_the_old_name_of_a_renamed_category_is_free_again(client):
    category = KBCategory.objects.create(name='Billing')
    category.name = 'Invoices'
    category.save()
    assert client.post(URL, {'name': 'Billing'}, format='json').status_code == 201


def test_names_without_latin_letters_do_not_collide(client):
    slugs = set()
    for name in ('การติดตั้ง', 'ใบแจ้งหนี้'):
        response = client.post(URL, {'name': name}, format='json')
        assert response.status_code == 201, response.content
        slugs.add(response.json()['slug'])
    assert len(slugs) == 2 and '' not in slugs
    assert client.post(URL, {'name': 'การติดตั้ง'}, format='json').status_code == 400


def test_a_numbered_slug_fits_its_column(client):
    KBCategory.objects.create(name='a' * 100)
    KBCategory.objects.create(name='a' * 99 + 'A')
    assert sorted(len(s) for s in KBCategory.objects.values_list('slug', flat=True)) == [100, 100]


def test_editing_a_category_keeps_its_name_and_slug(client):
    category = KBCategory.objects.create(name='Player setup')
    response = client.patch(f'{URL}{category.pk}/', {'name': 'Player setup', 'description': 'x'}, format='json')
    assert response.status_code == 200, response.content
    assert response.json()['slug'] == 'player-setup'


def someone_else_creates(monkeypatch, name, moment):
    """Another person's category is saved just before or just after this request chooses its slug."""
    real = KBCategory.free_slug

    def overtaken(self):
        monkeypatch.setattr(KBCategory, 'free_slug', real)
        if moment == 'before the slug':
            KBCategory.objects.create(name=name)
            return real(self)
        slug = real(self)
        KBCategory.objects.create(name=name)
        return slug
    monkeypatch.setattr(KBCategory, 'free_slug', overtaken)


@pytest.mark.parametrize('moment', ['before the slug', 'after the slug'])
@pytest.mark.parametrize('name', ['Player setup', 'การติดตั้ง'])
def test_the_same_name_created_by_two_people_at_once_is_refused(client, monkeypatch, name, moment):
    someone_else_creates(monkeypatch, name, moment)
    response = client.post(URL, {'name': name}, format='json')
    assert response.status_code == 400, response.content
    assert 'already exists' in response.json()['name'][0]
    assert KBCategory.objects.count() == 1


def test_the_same_name_is_refused_when_the_other_one_is_saved_last(client, monkeypatch):
    """The unique slug decides when the other category appears after the last look at the names."""
    from crm_app.serializers import KBCategorySerializer
    real, calls = KBCategorySerializer.validate_name, []

    def overtaken(self, value):
        calls.append(value)
        real(self, value)
        if len(calls) == 2:
            KBCategory.objects.create(name=value)
        return value
    monkeypatch.setattr(KBCategorySerializer, 'validate_name', overtaken)
    response = client.post(URL, {'name': 'Player setup'}, format='json')
    assert response.status_code == 400 and 'already exists' in response.json()['name'][0]
    assert KBCategory.objects.count() == 1 and len(calls) == 3


def test_a_similar_name_created_at_the_same_time_gets_its_own_slug(client, monkeypatch):
    someone_else_creates(monkeypatch, 'Set up', 'after the slug')
    response = client.post(URL, {'name': 'Set-up'}, format='json')
    assert response.status_code == 201, response.content
    assert response.json()['slug'] == 'set-up-2'
