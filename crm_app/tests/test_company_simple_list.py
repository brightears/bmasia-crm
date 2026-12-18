"""The company list behind the website's dropdowns (/api/v1/companies/simple/)."""
import pytest
from rest_framework.test import APIClient

from crm_app.models import Company, User


@pytest.mark.django_db
def test_simple_list_returns_exactly_the_fields_the_website_declares():
    """These fields are CompanyOption in bmasia-crm-frontend/src/types/index.ts. The invoice form and its
    test data are typed with it, so a field added or removed here has to change there too.
    """
    thai = Company.objects.create(
        name='A Thai fixture', country='Thailand', billing_entity='BMAsia (Thailand) Co., Ltd.')
    unknown = Company.objects.create(name='B fixture without a country', billing_entity='BMAsia Limited')
    client = APIClient()
    client.force_authenticate(User.objects.create_user(username='simple-list-test', role='Sales'))

    response = client.get('/api/v1/companies/simple/')

    assert response.status_code == 200
    assert response.json() == [
        {'id': str(thai.pk), 'name': 'A Thai fixture', 'country': 'Thailand',
         'billing_entity': 'BMAsia (Thailand) Co., Ltd.'},
        {'id': str(unknown.pk), 'name': 'B fixture without a country', 'country': '',
         'billing_entity': 'BMAsia Limited'},
    ]
