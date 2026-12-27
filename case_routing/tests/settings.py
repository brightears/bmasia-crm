"""The project's settings with this app added, for the tests of this app only.

    python -m pytest case_routing/tests --ds=case_routing.tests.settings
"""
from bmasia_crm.settings import *  # noqa: F401,F403
from bmasia_crm.settings import INSTALLED_APPS as _APPS

INSTALLED_APPS = [*_APPS, *(['case_routing'] if 'case_routing' not in _APPS else [])]
ROOT_URLCONF = 'case_routing.tests.urls'
CASE_ROUTING_ENABLED = False
CASE_NOTIFICATIONS_ENABLED = False
CASE_NOTIFICATION_ALLOWED_DOMAINS = ['office.example']
CASE_LINK_BASE_URL = 'https://crm.example'
