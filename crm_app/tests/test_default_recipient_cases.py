"""Who gets a document when nobody chose: the server and the send window read the same cases.

The website's half is bmasia-crm-frontend/src/utils/defaultRecipients.test.ts. "renewal" is the
server's alone: the website has no window for it.
"""
import json
from pathlib import Path

import pytest

from crm_app.models import Company, Contact
from crm_app.serializers import ContactSerializer
from crm_app.services import recipients

CASES = json.loads((Path(__file__).parent / 'fixtures' / 'default_recipient_cases.json').read_text(encoding='utf-8'))
RESOLVERS = {
    'quote': recipients.quote_recipients, 'contract': recipients.contract_recipients,
    'invoice': recipients.invoice_recipients, 'receipt': recipients.receipt_recipients,
    'renewal': recipients.manual_renewal_recipients,
}


@pytest.mark.parametrize('case', CASES, ids=[case['name'] for case in CASES])
@pytest.mark.django_db
def test_the_server_chooses_as_the_shared_cases_say(case):
    company = Company.objects.create(name='Example Recipient Hotel', billing_entity='BMAsia Limited')
    for number, fields in enumerate(case['contacts']):
        Contact.objects.create(company=company, name=f'Person {number}', **fields)
    chosen = {kind: sorted(resolver(company)) for kind, resolver in RESOLVERS.items()}
    assert chosen == {kind: sorted(emails) for kind, emails in case['expected'].items()}


@pytest.mark.django_db
def test_the_website_can_read_the_notification_list_but_not_change_it():
    company = Company.objects.create(name='Example Recipient Hotel', billing_entity='BMAsia Limited')
    contact = Contact.objects.create(company=company, name='Pat', email='pat@example.test', notification_types=['invoice'])
    assert ContactSerializer(contact).data['notification_types'] == ['invoice']
    serializer = ContactSerializer(contact, data={'notification_types': []}, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()
    contact.refresh_from_db()
    assert contact.notification_types == ['invoice']
