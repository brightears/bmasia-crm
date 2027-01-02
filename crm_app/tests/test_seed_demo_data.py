"""The local demo copy must keep working when the CRM gets a new app, and its practice clients must fit the training.

The seed runs in its own process, as a person would run it: demo_settings changes how sockets and mail work.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings

REPORT = '''
import json, django
django.setup()
from django.conf import settings
from django.contrib.auth import authenticate
from django.db.models import Count
from crm_app import models as m
from crm_app.services.renewals_page_service import build_renewals_view
from django.utils import timezone
today = timezone.localdate()
practice = m.Company.objects.filter(name__endswith='(Practice)')
rows = build_renewals_view(year=today.year, month=today.month)['rows']
print(json.dumps({
    'without_migrations': sorted(settings.MIGRATION_MODULES),
    'states': {r['company']: r['renewal']['state'] for r in rows},
    'invoices': sorted(m.Invoice.objects.filter(company__in=practice).values_list('status', flat=True)),
    'zones_match': all(c.contract_zones.count() == c.service_locations.count() > 0
                       for c in m.Contract.objects.filter(company__in=practice, status='Active')),
    'open_deals': m.Opportunity.objects.filter(company__in=practice).exclude(stage__in=['Won', 'Lost']).count(),
    'technical_cases': m.Ticket.objects.filter(company__in=practice, category='technical').count(),
    'kept_password': bool(authenticate(username='demo.sales', password='only-for-this-test')),
}))
'''


def run(demo_dir, *args):
    env = {key: value for key, value in os.environ.items() if not key.startswith('RENDER')}
    env.update(CRM_DEMO_DIR=str(demo_dir), PYTHONPATH=str(settings.BASE_DIR), CRM_DEMO_PASSWORD='only-for-this-test',
               DJANGO_SETTINGS_MODULE='bmasia_crm.demo_settings')
    done = subprocess.run([sys.executable, *args], capture_output=True, text=True, env=env, cwd=settings.BASE_DIR)
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout


@pytest.fixture(scope='module')
def seeded(tmp_path_factory):
    demo_dir = tmp_path_factory.mktemp('demo')
    run(demo_dir, 'manage.py', 'seed_demo_data', '--companies', '12', '--training')
    return json.loads(run(demo_dir, '-c', REPORT).splitlines()[-1])


def test_every_app_in_this_repository_is_built_from_its_models(seeded):
    ours = sorted(app for app in settings.INSTALLED_APPS if (Path(settings.BASE_DIR) / app / 'migrations').is_dir())
    assert 'crm_app' in ours
    assert seeded['without_migrations'] == ours


def test_this_months_renewals_are_the_practice_clients_in_every_state(seeded):
    assert seeded['states'] == {
        'Moonfish Hotel (Practice)': 'not_started', 'Paper Kite Cafe (Practice)': 'not_started',
        'Tin Drum Kitchen (Practice)': 'not_started', 'Blue Umbrella Resort (Practice)': 'drafted',
        'Silver Spoon Bistro (Practice)': 'sent', 'Night Kite Gym (Practice)': 'signed',
        'Glass Garden Spa (Practice)': 'invoiced', 'Copper Kettle Hotel (Practice)': 'invoiced',
        'Velvet Owl Bar (Practice)': 'paid', 'Red Lantern Mall (Practice)': 'lost',
    }


def test_practice_clients_cover_invoices_zones_a_deal_and_a_technical_case(seeded):
    assert seeded['invoices'] == ['Draft', 'Overdue', 'Paid', 'Sent']
    assert seeded['zones_match']
    assert seeded['open_deals'] == 2
    assert seeded['technical_cases'] == 1


def test_a_chosen_password_survives_a_reset(seeded):
    assert seeded['kept_password']
