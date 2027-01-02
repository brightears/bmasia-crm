"""Which clients came to us by signing up for Beat Breeze online."""
from django.db.models import Prefetch

from beat_breeze_link import conf
from beat_breeze_link.models import SELF_SIGNUP_ORIGINS, BeatBreezeLink

_READ = '_beat_breeze_sign_ups'


def with_signups(companies):
    """Reads it once per page. Without the link switched on, no query at all."""
    if not conf.enabled():
        return companies
    return companies.prefetch_related(Prefetch(
        'beat_breeze_links', queryset=BeatBreezeLink.objects.filter(account__origin__in=SELF_SIGNUP_ORIGINS),
        to_attr=_READ))


def is_self_signup(company) -> bool:
    if not conf.enabled():
        return False
    found = getattr(company, _READ, None)
    if found is None:
        return company.beat_breeze_links.filter(account__origin__in=SELF_SIGNUP_ORIGINS).exists()
    return bool(found)
