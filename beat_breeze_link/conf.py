"""Switches and limits. Everything is off until it is set; nothing here names a person."""
from __future__ import annotations

from uuid import UUID

from django.conf import settings

SCHEMA = 'beat-breeze.crm-sync.v1'
MAX_ACCOUNTS = 50  # per request
MAX_ZONES = 5000  # per account
MAX_PARTS = 200
MAX_BYTES = 2_000_000
STALE_AFTER_HOURS = 24
CASES_PER_RUN = 10  # new differences handed over after one sync, so that a first comparison is no flood


def enabled() -> bool:
    return getattr(settings, 'BEAT_BREEZE_LINK_ENABLED', False) is True


def cases_enabled() -> bool:
    return enabled() and getattr(settings, 'BEAT_BREEZE_CASES_ENABLED', False) is True


def case_account():
    """The active account the cases are recorded under, or None."""
    from django.contrib.auth import get_user_model
    name = str(getattr(settings, 'BEAT_BREEZE_CASE_USERNAME', '') or '').strip()
    return get_user_model().objects.filter(username=name, is_active=True).first() if name else None


def own_company():
    """Our own company record. A new sign-up is no client yet, and every case needs a company."""
    from crm_app.models import Company
    try:
        pk = UUID(str(getattr(settings, 'BEAT_BREEZE_OWN_COMPANY_ID', '') or '').strip())
    except ValueError:
        return None
    return Company.objects.filter(pk=pk).first()
