"""The demo seed must never fill anything but the local demo database."""
import os
import subprocess
import sys

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from crm_app.models import Company


@pytest.mark.django_db
def test_seed_refuses_normal_settings():
    with pytest.raises(CommandError, match='demo_settings'):
        call_command('seed_demo_data')
    assert not Company.objects.exists()


@pytest.mark.django_db
def test_seed_refuses_a_database_outside_the_demo_folder(tmp_path):
    with override_settings(LOCAL_DEMO=True, DEMO_DIR=tmp_path):
        with pytest.raises(CommandError, match='not the SQLite file'):
            call_command('seed_demo_data')
    assert not Company.objects.exists()


@pytest.mark.parametrize('extra, expected', [
    ({'RENDER': 'true'}, 'does not run on Render'),
    ({'DATABASE_URL': 'postgres://user:pass@db.example.com/live'}, 'django.db.backends.sqlite3'),
])
def test_demo_settings_never_use_a_server_database(tmp_path, extra, expected):
    env = {key: value for key, value in os.environ.items() if not key.startswith('RENDER')}
    env.update(extra, CRM_DEMO_DIR=str(tmp_path), PYTHONPATH=str(settings.BASE_DIR))
    code = 'from bmasia_crm import demo_settings as s; print(s.DATABASES["default"]["ENGINE"])'
    run = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert expected in run.stdout + run.stderr
