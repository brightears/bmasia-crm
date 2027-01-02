"""Settings for a LOCAL copy of the CRM with invented data. Never used on a server.

Used by ``manage.py seed_demo_data`` and described in docs/local-demo.md. It keeps the copy
on this machine:

- the database is a SQLite file in ``.demo/`` (git-ignored), whatever DATABASE_URL says;
- outgoing mail is written to ``.demo/mail/`` as files, also when code asks for SMTP by name;
- a connection to any address other than this machine raises an error;
- credentials for outside services are blanked before the normal settings are read.

It refuses to load on Render.
"""
import ipaddress
import os
import socket
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

if os.environ.get('RENDER') or os.environ.get('RENDER_SERVICE_ID'):
    raise ImproperlyConfigured('demo_settings is for a local copy only and does not run on Render.')

os.environ.pop('DATABASE_URL', None)
for _name in (
    'SOUNDTRACK_API_TOKEN', 'SOUNDTRACK_CLIENT_ID', 'SOUNDTRACK_CLIENT_SECRET', 'ANTHROPIC_API_KEY',
    'PROSPECT_REPLY_IMAP_PASSWORD', 'WINBACK_GMAIL_ADDRESS', 'EMAIL_HOST_USER', 'EMAIL_HOST_PASSWORD',
    'GOOGLE_CAPTURE_SERVICE_ACCOUNT', 'GOOGLE_CAPTURE_KEY_FILE',
):
    os.environ[_name] = ''
os.environ['GOOGLE_CAPTURE_ENABLED'] = 'False'
os.environ['GOOGLE_CAPTURE_CREDENTIALS_MODE'] = 'off'

from .settings import *  # noqa: E402,F401,F403
from .settings import BASE_DIR, INSTALLED_APPS, REST_FRAMEWORK  # noqa: E402

LOCAL_DEMO = True
DEBUG = True
ALLOWED_HOSTS = ['localhost', '127.0.0.1', '[::1]', 'testserver']

DEMO_DIR = Path(os.environ.get('CRM_DEMO_DIR') or BASE_DIR / '.demo')
DEMO_DIR.mkdir(parents=True, exist_ok=True)

DATABASES = {'default': {
    'ENGINE': 'django.db.backends.sqlite3',
    'NAME': DEMO_DIR / 'demo.sqlite3',
    'OPTIONS': {'timeout': 20},
}}
# Some old migrations contain PostgreSQL-only SQL: build the tables from the models instead. Worked out for every
# app in this repository, because an app that keeps its migrations cannot depend on one that has none.
MIGRATION_MODULES = {app: None for app in INSTALLED_APPS if (Path(BASE_DIR) / app / 'migrations').is_dir()}

CORS_ALLOW_ALL_ORIGINS = True
# Scripts that walk every page as every role pass the hourly limits meant for real users.
REST_FRAMEWORK = {**REST_FRAMEWORK, 'DEFAULT_THROTTLE_RATES': {'anon': '10000/hour', 'user': '100000/hour'}}

EMAIL_BACKEND = 'django.core.mail.backends.filebased.EmailBackend'
EMAIL_FILE_PATH = DEMO_DIR / 'mail'
MEDIA_ROOT = DEMO_DIR / 'uploads'

# The review queue is off by default; on here so its page can be looked at.
CHANGE_PROPOSALS_ENABLED = True


def _mail_to_files():
    """Code that asks for the SMTP backend by name gets the file backend too."""
    from django.core.mail.backends import filebased, smtp

    class FilesInsteadOfSmtp(filebased.EmailBackend):
        def __init__(self, *args, **kwargs):
            super().__init__(fail_silently=kwargs.get('fail_silently', False), file_path=str(EMAIL_FILE_PATH))

    smtp.EmailBackend = FilesInsteadOfSmtp


def _stay_on_this_machine():
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def refuse_other_machines(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            host = str(address[0]).split('%', 1)[0]
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = host == 'localhost'
            if not local:
                raise ConnectionRefusedError(f'The local demo copy does not connect to {host}.')

    def connect(self, address):
        refuse_other_machines(self, address)
        return real_connect(self, address)

    def connect_ex(self, address):
        refuse_other_machines(self, address)
        return real_connect_ex(self, address)

    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex


_mail_to_files()
_stay_on_this_machine()
