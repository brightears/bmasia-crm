"""The business day: BMAsia runs on Bangkok time.

A date the CRM stamps on a record (sent, accepted, ended, paid, issued) and every
"is this today / overdue / expired" check uses the calendar day in ``TIME_ZONE``
(Asia/Bangkok), not the UTC date. Between 00:00 and 07:00 in Bangkok the UTC date
is still the previous day, so ``timezone.now().date()`` stamps yesterday.

Instants (``*_at`` timestamps, expiry of tokens, "24 hours ago") stay
``timezone.now()``; only calendar days go through here.
"""
from datetime import timedelta

from dateutil.relativedelta import relativedelta
from django.utils import timezone


def business_today():
    """Today's date in Bangkok (the project's ``TIME_ZONE``)."""
    return timezone.localdate()


def term_end(start, months):
    """The last day of a term of whole months: one year from 1 Jan 2027 ends 31 Dec 2027.

    The day before the anniversary. When the anniversary month is too short for the start
    day (29 Feb + 1 year, 31 Jan + 1 month) the term ends on that month's last day.
    The contract form uses the same rule (bmasia-crm-frontend/src/utils/contractTerm.ts).
    """
    anniversary = start + relativedelta(months=months)
    return anniversary if anniversary.day < start.day else anniversary - timedelta(days=1)


def renewal_start(previous_end):
    """A renewal starts the day after the old term's last day."""
    return previous_end + timedelta(days=1)
