"""The example request and answer that Beat Breeze's own tests use too (backend/tests/fixtures/crm_sync there).

Change a field only together with both copies; then neither side can move away from the other unseen.
"""
import json
from datetime import date
from pathlib import Path

from beat_breeze_link.models import BeatBreezeAccount, BeatBreezeLink
from beat_breeze_link.tests.conftest import contract
from crm_app.models import Company

FIXTURES = Path(__file__).parent / 'fixtures'


def test_the_example_request_gets_the_example_answer(beat_breeze):
    request, answer = (json.loads((FIXTURES / f'{name}.json').read_text()) for name in ('request', 'answer'))
    first = {**request, 'run': {**request['run'], 'id': '5b0c8d4e-0000-4000-8000-000000000000',
                                'generated_at': '2027-01-02T04:00:00+00:00'}}
    assert beat_breeze.post(first).json()['accounts'][0]['crm'] is None
    company = Company.objects.create(id='c1000000-0000-4000-8000-000000000001', name='Example Riverside Hotel Co.',
                                     contracted_product='beatbreeze', contracted_zone_count=3)
    old = contract(company, 'EX-2026-001', date(2027, 1, 19), status='Renewed')
    contract(company, 'EX-2027-002', date(2028, 1, 19), start=date(2027, 1, 20), renewed_from=old)
    BeatBreezeLink.objects.create(account=BeatBreezeAccount.objects.get(name='Example Riverside Hotel'), company=company)
    assert beat_breeze.post(request).json() == answer
