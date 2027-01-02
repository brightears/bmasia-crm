"""Compares an account in Beat Breeze with the contracts of its clients in the CRM.

Only reads, and never decides which side is right. The CRM is where corporate contracts are kept and
Beat Breeze decides when music stops, so the case to catch is a renewal that reached only the CRM.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import timedelta

from django.db.models import Count

from beat_breeze_link.changes import count, day
from beat_breeze_link.models import BeatBreezeLink
from case_routing import policy
from crm_app.data_quality import product_of
from crm_app.dates import business_today
from crm_app.models import Contract
from crm_app.services.renewal_candidates import is_one_off

HIGH, MEDIUM, LOW = 'high', 'medium', 'low'
LEVELS = (HIGH, MEDIUM, LOW)
SOON = timedelta(days=30)
# A year's term ends on the anniversary in Beat Breeze and on the day before in the CRM.
SAME = timedelta(days=1)
ENDED = ('Renewed', 'Expired', 'Cancelled')
DATED_PLANS = ('contract', 'trial')


@dataclass(frozen=True)
class Difference:
    kind: str
    level: str
    text: str
    crm: str = ''
    beat_breeze: str = ''


@dataclass
class CrmSide:
    companies: list = field(default_factory=list)
    terms: list = field(default_factory=list)  # the contracts that count now
    pending: object = None  # a renewal that is only a draft or sent
    zones: int | None = None
    zones_source: str = ''
    shared: int = 0  # other accounts linked to the same clients
    product_unsure: bool = False

    @property
    def main(self):
        """The term with the latest end; one without an end date is the latest."""
        return max(self.terms, key=_end_key) if self.terms else None


def _end_key(contract):
    return (contract.end_date is None, contract.end_date or contract.start_date)


def _standing(active):
    """Active terms without those that another active one follows."""
    followed = {row.renewed_from_id for row in active}
    return [row for row in active if row.pk not in followed and not (
        row.end_date and any(other.start_date > row.end_date for other in active))]


def _of_product(contracts):
    usable = [row for row in contracts if not is_one_off(
        row.service_type, row.lifecycle_type, row.contract_type, row.billing_frequency)]
    by_product = {}
    for row in usable:
        by_product.setdefault(product_of(row.service_type, row.company.contracted_product), []).append(row)
    if 'Beat Breeze' in by_product:
        return by_product['Beat Breeze'], False
    return by_product.get('Other', []), bool(by_product.get('Other'))


def crm_sides(accounts) -> dict:
    """{account id: CrmSide} for the linked ones, in three queries."""
    links = list(BeatBreezeLink.objects.filter(account__in=[row.pk for row in accounts]).select_related('company')
                 .order_by('company__name'))
    company_ids = {link.company_id for link in links}
    contracts, others = {}, {}
    for row in (Contract.objects.filter(company__in=company_ids).select_related('company')
                .annotate(locations=Count('service_locations')).order_by('pk')):
        contracts.setdefault(row.company_id, []).append(row)
    for account_id, company_id in BeatBreezeLink.objects.filter(
            company__in=company_ids, account__gone_at=None).values_list('account_id', 'company_id'):
        others.setdefault(company_id, set()).add(account_id)
    sides = {}
    for link in links:
        side = sides.setdefault(link.account_id, CrmSide())
        side.companies.append(link.company)
        side.shared += len(others.get(link.company_id, set()) - {link.account_id})
        rows, unsure = _of_product(contracts.get(link.company_id, []))
        side.product_unsure |= unsure
        terms = _standing([row for row in rows if row.status == 'Active'])
        if not terms:
            over = [row for row in rows if row.status in ENDED]
            terms = [max(over, key=_end_key)] if over else []
        side.terms += terms
        waiting = [row for row in rows if row.status in ('Draft', 'Sent')
                   and all(_end_key(row) > _end_key(term) for term in terms)]
        if waiting:
            side.pending = max([*waiting, *([side.pending] if side.pending else [])], key=_end_key)
        # The renewal book's rule: the contract's own locations, else the count on the company.
        located = sum(row.locations for row in terms)
        found = located or (link.company.contracted_zone_count if terms else 0) or 0
        if found:
            side.zones = (side.zones or 0) + found
            side.zones_source = 'contract locations' if located else 'zone count on the company'
    return sides


def _date_differences(account, side, today):
    main, bb_end = side.main, account.ends_on
    if main is None:
        if account.plan == 'contract' and account.state != 'ended':
            yield Difference('no_contract', LOW, 'Beat Breeze has a contract for this client, but the CRM has none for '
                             'Beat Breeze.', beat_breeze=day(bb_end))
        return
    active = main.status == 'Active'
    runs_now = active and (main.end_date is None or main.end_date >= today)
    if bb_end is None or account.plan not in DATED_PLANS:
        if runs_now and account.plan == 'none':
            yield Difference('no_plan', MEDIUM, f'The CRM has an active contract until {day(main.end_date)}, but Beat '
                             'Breeze has no plan for this client.', day(main.end_date), 'no plan')
        return
    ends = {row.end_date for row in side.terms}
    if len(side.terms) > 1 and (None in ends or max(ends) - min(ends) > SAME):
        listed = ', '.join(f'{row.contract_number}: {day(row.end_date)}' for row in side.terms[:5])
        yield Difference('several_terms', LOW, 'The CRM has several contracts with different end dates, so a person has to '
                         f'compare them. Beat Breeze ends on {day(bb_end)}.', listed, day(bb_end))
        return
    values = day(main.end_date), day(bb_end)
    if main.status == 'Cancelled':
        if (account.music_stops_on or bb_end) >= today:
            then = f'until {day(account.music_stops_on or bb_end)}'
            if account.renews:
                then = f'on, because the contract there renews by itself on {day(bb_end)}'
            yield Difference('crm_cancelled', MEDIUM, 'The contract is cancelled in the CRM, but music in Beat Breeze '
                             f'runs {then}.', 'cancelled', day(bb_end))
    elif active and (main.end_date is None or main.end_date - bb_end > SAME):
        if account.renews and bb_end >= today:
            return  # Beat Breeze starts the next term by itself on that day
        stops = account.music_stops_on or bb_end
        until = f'until {day(main.end_date)}' if main.end_date else 'without an end date'
        verb = 'stopped' if stops < today else 'stops'
        yield Difference('crm_later', HIGH if bb_end <= today + SOON else MEDIUM,
                         f'The CRM contract runs {until}, but the music in Beat Breeze {verb} on {day(stops)}.', *values)
    elif main.end_date and bb_end - main.end_date > SAME:
        over = main.end_date < today
        if over and stopped(account, today):
            return
        yield Difference('crm_ended' if over else 'beat_breeze_later', MEDIUM if over else LOW,
                         f"The CRM contract {'ended' if over else 'ends'} on {day(main.end_date)}, but Beat Breeze runs "
                         f'until {day(bb_end)}.', *values)


def stopped(account, today):
    return bool(account.music_stops_on and account.music_stops_on < today)


def _zone_differences(account, side, today):
    # An account that shares its client with others has only some of the client's zones.
    if (account.plan in DATED_PLANS and not stopped(account, today) and not side.shared and side.zones
            and account.zones_allowed is not None and side.zones != account.zones_allowed):
        yield Difference('zones', LOW, f'The CRM has {count(side.zones)}, the Beat Breeze plan allows '
                         f'{account.zones_allowed}.', str(side.zones), str(account.zones_allowed))


def differences(account, side, today=None) -> list[Difference]:
    if account.gone_at or side is None:
        return []
    today = today or business_today()
    found = [*_date_differences(account, side, today), *_zone_differences(account, side, today)]
    return sorted(found, key=lambda row: LEVELS.index(row.level))


def _term(contract):
    return contract and {
        'number': contract.contract_number, 'status': contract.status,
        'starts_on': contract.start_date.isoformat(),
        'ends_on': contract.end_date.isoformat() if contract.end_date else None}


def _link(company):
    base = policy.link_base()
    return f'{base}/companies/{company.pk}' if base else ''


def answer(account, side, today=None) -> dict | None:
    """The CRM's side as Beat Breeze and the page get it. No prices. None while nobody has linked the account."""
    if side is None:
        return None
    return {
        'companies': [{'id': str(row.pk), 'name': row.name, 'url': _link(row)} for row in side.companies],
        'contract': _term(side.main), 'pending': _term(side.pending), 'other_contracts': max(len(side.terms) - 1, 0),
        'zones': side.zones, 'zones_source': side.zones_source,
        'shared_with': side.shared, 'product_unsure': side.product_unsure,
        'differences': [asdict(row) for row in differences(account, side, today)],
    }
