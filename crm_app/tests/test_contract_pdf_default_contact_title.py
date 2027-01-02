"""The combined corporate participation layout prints the default contact title.

It names the supplier contact twice: in the supplier table and in the support
section. All fixtures are synthetic.
"""
import pytest

from crm_app.tests.test_contract_pdf_corporate_format_errors import _response
from crm_app.tests.test_contract_pdf_malformed_markup import _corporate
from crm_app.tests.test_contract_pdf_stored_text_escaping import agreement  # noqa: F401
from crm_app.tests.test_contract_pdf_v2 import _text

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('billing_entity', ['BMAsia (Thailand) Co., Ltd.', 'BMAsia Limited'])
def test_corporate_participation_prints_the_default_contact_title(agreement, billing_entity):  # noqa: F811
    _corporate(agreement)
    agreement.company.billing_entity = billing_entity
    agreement.company.save()

    response = _response(agreement)

    assert response.status_code == 200, getattr(response, 'data', None)
    text = _text(response.content)
    assert 'Primary contact at Supplier Norbert Platzer, General Manager' in text
    assert 'Primary Account Manager: Norbert Platzer, General Manager' in text
    assert 'Director of Operations' not in text
