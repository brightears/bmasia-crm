"""The renewal work list for the renewals agent: facts per term, no decision what to do next.

Every non-Draft term that ended in the last ``months_back`` months or ends by the last day of
next month, renewed and lost ones included, so that the list can be compared row by row with
the renewal sheets. What is due today (reminder, contract, follow-up 1 to 4, a question) is
decided by the agent's own rule, which is the same for the sheets and for this list.

State, renewal month and linked renewal come from ``renewals_page_service``: the agent and the
Renewals page can't disagree about a term.
"""
from __future__ import annotations

from datetime import date
from uuid import UUID

from crm_app.dates import business_today
from crm_app.services.renewal_candidates import ONE_OFF_CONTRACT_TYPE, ONE_OFF_SERVICE_TYPES
from crm_app.services.renewals_page_service import (
    _month_end, _r3_placeholder_ids, _rows_queryset, _shift_month, assign_live_candidates, month_of, renewals_row,
)

MONTHS_BACK_MAX = 24
_COPIED = ('contract_id', 'contract_number', 'company_id', 'company', 'corporate_group', 'property_name', 'country',
           'entity', 'currency', 'value', 'zones', 'start_date', 'end_date', 'status', 'is_addon', 'never_activated',
           'tracking')
_RENEWAL_COPIED = ('contract_id', 'contract_number', 'status', 'start_date', 'end_date', 'value', 'currency',
                   'sent_date', 'signed_date')


def _renewal_type(contract):
    if contract.contract_type == ONE_OFF_CONTRACT_TYPE or contract.service_type in ONE_OFF_SERVICE_TYPES:
        return 'one_time'
    return 'auto' if contract.auto_renew else 'renew'


def _item(contract, row):
    renewal, successor = row['renewal'], row['renewal']['successor']
    year, month = month_of(contract.end_date, 'funnel') if contract.end_date else (None, None)
    return {
        **{key: row[key] for key in _COPIED},
        'product': row['product_display'],
        'renewal_month': f'{year}-{month:02d}' if year else None,
        'renewal_type': _renewal_type(contract),
        'state': renewal['state'],
        'state_label': renewal['label'],
        'bucket': renewal['summary_bucket'],
        'attention': renewal['attention_label'],
        'renewal': {key: successor[key] for key in _RENEWAL_COPIED} if successor else None,
        'live_unlinked': [c['contract_number'] for c in renewal['live_unlinked']],
    }


def _uuid(value, name):
    try:
        return UUID(str(value))
    except ValueError:
        raise ValueError(f'{name} must be a UUID') from None


def build_worklist(*, months_back=12, company_id='', contract_id='', today=None):
    """Plain dict. Raises ValueError on bad parameters. With ``contract_id`` the window does not apply."""
    today = today or business_today()
    if isinstance(months_back, bool) or not isinstance(months_back, int) or not 0 <= months_back <= MONTHS_BACK_MAX:
        raise ValueError(f'months_back must be 0-{MONTHS_BACK_MAX}')
    start = date(*_shift_month(today.year, today.month, -months_back), 1)
    end = _month_end(*_shift_month(today.year, today.month, 1))
    terms = _rows_queryset()
    if contract_id:
        terms = terms.filter(pk=_uuid(contract_id, 'contract_id'))
    else:
        terms = terms.filter(end_date__gte=start, end_date__lte=end)
    if company_id:
        terms = terms.filter(company_id=_uuid(company_id, 'company_id'))
    terms = list(terms.order_by('end_date', 'company__name', 'pk'))
    r3_ids = _r3_placeholder_ids(c.pk for c in terms)
    assigned = assign_live_candidates((c.company_id for c in terms), today)
    return {
        'as_of': today.isoformat(),
        'window': None if contract_id else {'start': start.isoformat(), 'end': end.isoformat()},
        'count': len(terms),
        'terms': [_item(c, renewals_row(c, today, r3_ids, assigned)) for c in terms],
    }
