"""What the website's zone form reads and sends back (/api/v1/zones/<id>/)."""
import pytest
from rest_framework.test import APIClient

from crm_app.models import Company, Device, User, Zone

# The fields ZoneForm.tsx sends, all of them on every save (bmasia-crm-frontend/src/components/ZoneForm.tsx).
FORM_FIELDS = ['company', 'name', 'platform', 'status', 'soundtrack_zone_id', 'device', 'device_name', 'notes']


@pytest.fixture
def zone(db):
    company = Company.objects.create(name='Zone form fixture')
    device = Device.objects.create(company=company, name='Lobby PC', device_type='pc')
    return Zone.objects.create(
        company=company, device=device, name='Lobby', platform='soundtrack', status='online',
        soundtrack_zone_id='st-fixture', device_name='Lobby PC', notes='Behind the bar')


@pytest.fixture
def client(db):
    client = APIClient()
    client.force_authenticate(User.objects.create_user(username='zone-form-test', role='Tech'))
    return client


def as_the_form_sends_it(answer):
    """ZoneForm fills its fields from the answer; an empty device is sent as null, other empty fields as ''."""
    return {field: answer[field] or (None if field == 'device' else '') for field in FORM_FIELDS}


def test_a_zone_read_and_saved_unchanged_keeps_its_device(zone, client):
    url = f'/api/v1/zones/{zone.pk}/'
    read = client.get(url)
    assert read.status_code == 200
    assert read.json()['device'] == str(zone.device_id)

    saved = client.patch(url, as_the_form_sends_it(read.json()), format='json')

    assert saved.status_code == 200, saved.content
    assert saved.json()['device'] == str(zone.device_id)
    stored = Zone.objects.get(pk=zone.pk)
    for field in ('company_id', 'device_id', 'name', 'platform', 'status', 'soundtrack_zone_id', 'device_name', 'notes'):
        assert getattr(stored, field) == getattr(zone, field), field


def test_the_zone_list_gives_the_device_too(zone, client):
    rows = client.get('/api/v1/zones/').json()['results']
    assert [row['device'] for row in rows] == [str(zone.device_id)]


def test_choosing_no_device_removes_the_link(zone, client):
    answer = client.get(f'/api/v1/zones/{zone.pk}/').json()
    client.patch(f'/api/v1/zones/{zone.pk}/', as_the_form_sends_it({**answer, 'device': ''}), format='json')
    assert Zone.objects.get(pk=zone.pk).device_id is None
