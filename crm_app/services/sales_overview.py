"""Figures for the Sales page (/sales) and the deal lists behind them.

One rule keeps the page honest: a figure and the list it opens come from the same
function. Every figure is a "cell" that carries the filters it was counted with;
the deals endpoint runs those same filters through ``select_deals`` again, so the
list always adds up to the number that opened it.

Definitions
- Open: not Won, not Lost, and active (``Opportunity.objects.open()``).
- Renewals and cold prospecting leads (``deal_kind``) are in no total of new business.
  They have their own sections, and are counted only when a section is asked for by name.
- A second copy of a deal (``duplicate_of`` or lost reason ``duplicate``) is in no figure at all.
- Won / lost in a year: by ``actual_close_date``. A closed deal without that date is
  in no year or month; the page says how many there are.
- Archived deals (``is_active`` False) are never counted.
- Currency: the one set on the deal, else the billing entity's. Amounts are never added across currencies.
- Section: every deal is in exactly one, so the lines of the overview add up to its totals.

It only reads.
"""
import calendar
import re
from datetime import date
from decimal import Decimal

from crm_app.models import Company, MonthlyRevenueTarget, Opportunity
from crm_app.permissions import FINANCE_ROLES, OWNER_ROLE

NOT_SET = 'not_set'
SALES, PARTNERS, SIGNUPS = 'sales', 'partners', 'signups'
RENEWALS, PROSPECTS = 'renewals', 'prospects'
OPEN, WON, LOST, DECIDED = 'open', 'won', 'lost', 'decided'

ENTITIES = {'hk': 'BMAsia Limited', 'th': Opportunity.THAI_ENTITY}
TARGET_ENTITIES = {'bmasia_hk': 'hk', 'bmasia_th': 'th'}

_PRODUCTS = {key for key, _ in Opportunity.SERVICE_TYPE_CHOICES} | {NOT_SET}
_MARKETS = {key for key, _ in Opportunity.MARKET_CHOICES}
_KINDS = {key for key, _ in Opportunity.DEAL_KIND_CHOICES} - set(Opportunity.SEPARATE_KINDS) | {NOT_SET}
_REASONS = {key for key, _ in Opportunity.LOST_REASON_CHOICES} - {Opportunity.DUPLICATE} | {NOT_SET}
_INDUSTRIES = {key for key, _ in Company.INDUSTRY_CHOICES} | {NOT_SET}
_FLAG = {'1'}

# Filters with a fixed set of values. Anything else is refused: a filter that was
# quietly ignored would open a list that does not match its number.
_CHOICES = {
    'section': {SALES, PARTNERS, SIGNUPS, RENEWALS, PROSPECTS},
    'product': _PRODUCTS,
    'market': _MARKETS,
    'entity': set(ENTITIES),
    'kind': _KINDS,
    'currency': {key for key, _ in Opportunity.CURRENCY_CHOICES},
    'outcome': {OPEN, WON, LOST, DECIDED},
    'stage': {key for key, _ in Opportunity.STAGE_CHOICES},
    'industry': _INDUSTRIES,
    'reason': _REASONS,
    'overdue': _FLAG,
    'no_follow_up': _FLAG,
    'undated': _FLAG,
    'via_partner': _FLAG,
}
# What narrows the whole page. The first three pick a view, the industry applies to any view.
VIEW_KEYS = ('section', 'product', 'market')
SCOPE_KEYS = (*VIEW_KEYS, 'industry')

# The four views, then what is in none of them.
LINES = (
    ('beatbreeze_thailand', {'section': SALES, 'product': 'beatbreeze', 'market': 'thailand'}),
    ('beatbreeze_international', {'section': SALES, 'product': 'beatbreeze', 'market': 'international'}),
    ('soundtrack_thailand', {'section': SALES, 'product': 'soundtrack', 'market': 'thailand'}),
    ('soundtrack_international', {'section': SALES, 'product': 'soundtrack', 'market': 'international'}),
    ('undecided', {'section': SALES, 'product': 'undecided'}),
    (NOT_SET, {'section': SALES, 'product': NOT_SET}),
    (PARTNERS, {'section': PARTNERS}),
    (SIGNUPS, {'section': SIGNUPS}),
)
SEPARATE_LINES = (
    (RENEWALS, {'section': RENEWALS}),
    (PROSPECTS, {'section': PROSPECTS}),
)

BIGGEST_LIMIT = 5
OVERDUE_LIMIT = 8


def parse_filters(params, allowed=None):
    """The filters in ``params`` (a dict of strings), checked. Raises ValueError with a plain message."""
    known = set(_CHOICES) | {'closed_year', 'closed_month', 'closed_until', 'q'}
    out = {}
    for key, raw in params.items():
        value = (raw or '').strip()
        if key not in known or (allowed is not None and key not in allowed):
            raise ValueError(f'{key} is not a filter here')
        if not value:
            continue
        if key in _CHOICES and value not in _CHOICES[key]:
            raise ValueError(f'{key} must be one of: {", ".join(sorted(_CHOICES[key]))}')
        if key == 'closed_year':
            parse_year(value)
        if key == 'closed_month' and not (re.fullmatch(r'[0-9]{1,2}', value) and 1 <= int(value) <= 12):
            raise ValueError('closed_month must be 1 to 12')
        if key == 'closed_until':
            try:
                date.fromisoformat(value)
            except ValueError:
                raise ValueError('closed_until must be a date like 2026-12-24') from None
        out[key] = value[:200] if key == 'q' else value
    return out


def parse_year(value):
    if not re.fullmatch(r'[0-9]{4}', str(value)) or not 2000 <= int(value) <= 2100:
        raise ValueError('year must be a year like 2026')
    return int(value)


def load_deals(user):
    """Every deal this user may see that can be in a figure, as a list."""
    return list(
        Opportunity.objects.visible_to(user).counted()
        .select_related('company', 'owner', 'partner_company').order_by('name', 'pk'))


def is_open(deal):
    return deal.stage not in Opportunity.CLOSED_STAGES


def _is_late(deal, today):
    return is_open(deal) and deal.follow_up_date is not None and deal.follow_up_date < today


def _matches(deal, f, today):
    if 'section' not in f and deal.section in (RENEWALS, PROSPECTS):
        return False
    outcome = f.get('outcome')
    if outcome == OPEN and not is_open(deal):
        return False
    if outcome == WON and deal.stage != 'Won':
        return False
    if outcome == LOST and deal.stage != 'Lost':
        return False
    if outcome == DECIDED and is_open(deal):
        return False
    for key, value in (
        ('section', deal.section), ('product', deal.service_type or NOT_SET), ('market', deal.effective_market),
        ('kind', deal.deal_kind or NOT_SET), ('currency', deal.effective_currency), ('stage', deal.stage), ('industry', deal.company.industry or NOT_SET),
        ('reason', deal.lost_reason or NOT_SET),
    ):
        if key in f and f[key] != value:
            return False
    if 'entity' in f and deal.company.billing_entity != ENTITIES[f['entity']]:
        return False
    if 'overdue' in f and not _is_late(deal, today):
        return False
    if 'no_follow_up' in f and not (is_open(deal) and deal.follow_up_date is None):
        return False
    if 'via_partner' in f and deal.partner_company_id is None:
        return False
    if 'undated' in f and (is_open(deal) or deal.actual_close_date is not None):
        return False
    if {'closed_year', 'closed_month', 'closed_until'} & set(f):
        closed = None if is_open(deal) else deal.actual_close_date
        if closed is None:
            return False
        if 'closed_year' in f and closed.year != int(f['closed_year']):
            return False
        if 'closed_month' in f and closed.month != int(f['closed_month']):
            return False
        if 'closed_until' in f and closed > date.fromisoformat(f['closed_until']):
            return False
    if 'q' in f:
        text = f'{deal.name} {deal.company.name} {deal.company.country}'.lower()
        if f['q'].lower() not in text:
            return False
    return True


def select_deals(deals, filters, today):
    return [deal for deal in deals if _matches(deal, filters, today)]


def _values(deals):
    totals = {}
    for deal in deals:
        if deal.expected_value:
            totals[deal.effective_currency] = totals.get(deal.effective_currency, Decimal('0')) + deal.expected_value
    return [{'currency': c, 'total': str(totals[c].quantize(Decimal('0.01')))} for c in sorted(totals)]


def summarise(deals):
    """Count, zones and value of a list of deals, and how many have no zones or no value recorded."""
    return {
        'count': len(deals),
        'zones': sum(deal.zone_count or 0 for deal in deals),
        'zones_missing': sum(1 for deal in deals if deal.zone_count is None),
        'values': _values(deals),
        'value_missing': sum(1 for deal in deals if not deal.expected_value),
    }


def _same_day_last_year(day):
    year = day.year - 1
    return day.replace(year=year, day=min(day.day, calendar.monthrange(year, day.month)[1]))


def deal_row(deal, today):
    late = _is_late(deal, today)
    return {
        'id': str(deal.pk),
        'name': deal.name,
        'company': str(deal.company_id),
        'company_name': deal.company.name,
        'country': deal.company.country,
        'industry': deal.company.industry,
        'industry_label': deal.company.get_industry_display() if deal.company.industry else '',
        'product': deal.service_type or '',
        'kind': deal.deal_kind,
        'market': deal.effective_market,
        'section': deal.section,
        'stage': deal.stage,
        'value': str(deal.expected_value) if deal.expected_value else None,
        'currency': deal.effective_currency,
        'zone_count': deal.zone_count,
        'probability': deal.probability,
        'owner_name': (deal.owner.get_full_name() or deal.owner.username) if deal.owner else '',
        'follow_up_date': deal.follow_up_date.isoformat() if deal.follow_up_date else None,
        'next_step': deal.next_step,
        'days_overdue': (today - deal.follow_up_date).days if late else None,
        'expected_close_date': deal.expected_close_date.isoformat() if deal.expected_close_date else None,
        'actual_close_date': deal.actual_close_date.isoformat() if deal.actual_close_date else None,
        'lost_reason': deal.lost_reason,
        'lost_reason_label': deal.get_lost_reason_display() if deal.lost_reason else '',
        'partner_name': deal.partner_company.name if deal.partner_company else '',
        'lead_source': deal.lead_source,
    }


def _by_value(deals):
    return sorted(deals, key=lambda d: (-(d.expected_value or 0), d.name.lower(), str(d.pk)))


def _in_reading_order(deals, filters):
    """Late follow-ups oldest first, closed deals newest first, everything else biggest first."""
    if 'overdue' in filters:
        return sorted(deals, key=lambda d: (d.follow_up_date, d.name.lower(), str(d.pk)))
    if filters.get('outcome') in (WON, LOST, DECIDED):
        return sorted(_by_value(deals), key=lambda d: d.actual_close_date or date.min, reverse=True)
    return _by_value(deals)


def build_deal_list(user, filters, today):
    deals = select_deals(load_deals(user), filters, today)
    return {
        'as_of': today.isoformat(),
        'filters': filters,
        'visibility': _visibility(user),
        'total': summarise(deals),
        'deals': [deal_row(deal, today) for deal in _in_reading_order(deals, filters)],
    }


def _visibility(user):
    return 'own' if user.role == 'Sales' else 'all'


def _targets(user, scope, year, cell):
    """The year's new-business targets (MonthlyRevenueTarget) next to what was won.

    Targets are kept per billing entity, not per product, so a product or section view has none.
    They are shown to the roles that can read them on /revenue/targets/, plus the owners.
    """
    if user.role not in (*FINANCE_ROLES, OWNER_ROLE):
        return {'status': 'hidden', 'rows': []}
    if set(scope) - {'market'}:
        return {'status': 'not_split', 'rows': []}
    grouped = {}
    for target in MonthlyRevenueTarget.objects.filter(year=year, category='new'):
        if not (target.target_revenue or target.target_contract_count):
            continue
        entity = TARGET_ENTITIES.get(target.billing_entity)
        if entity is None or (scope.get('market') and (scope['market'] == 'thailand') != (entity == 'th')):
            continue
        row = grouped.setdefault((entity, target.currency), {'months': set(), 'value': Decimal('0'), 'deals': 0})
        row['months'].add(target.month)
        row['value'] += target.target_revenue or 0
        row['deals'] += target.target_contract_count or 0
    rows = [{
        'entity': entity,
        'currency': currency,
        'months_set': len(row['months']),
        'target_value': str(row['value'].quantize(Decimal('0.01'))),
        'target_deals': row['deals'],
        'won': cell({'entity': entity, 'outcome': WON, 'closed_year': str(year)}),
    } for (entity, currency), row in sorted(grouped.items())]
    return {'status': 'set' if rows else 'none', 'rows': rows}


def build_overview(user, scope, year, today):
    deals = load_deals(user)
    closed = {'closed_year': str(year)}
    current = year == today.year

    def cell(filters):
        return {**summarise(select_deals(deals, filters, today)), 'filters': filters}

    def scoped(**filters):
        return cell({**scope, **filters})

    def figures(line):
        out = {
            'open': cell({**line, 'outcome': OPEN}),
            'won': cell({**line, 'outcome': WON, **closed}),
            'lost': cell({**line, 'outcome': LOST, **closed}),
        }
        if current:
            out['won_month'] = cell({**line, 'outcome': WON, **closed, 'closed_month': str(today.month)})
        return out

    totals = figures(scope)
    totals['decided'] = scoped(outcome=DECIDED, **closed)
    decided = totals['decided']['count']
    until = {'closed_until': _same_day_last_year(today).isoformat()} if current else {}
    previous = {'closed_year': str(year - 1)}

    months = []
    for month in range(1, 13):
        this = scoped(outcome=WON, **closed, closed_month=str(month))
        ahead = year > today.year or (current and month > today.month)
        months.append({
            'month': month,
            'current': None if ahead and not this['count'] else this,
            'previous': scoped(outcome=WON, **previous, closed_month=str(month)),
        })

    lost = select_deals(deals, {**scope, 'outcome': LOST, **closed}, today)
    won = select_deals(deals, {**scope, 'outcome': WON, **closed}, today)
    open_deals = select_deals(deals, {**scope, 'outcome': OPEN}, today)
    late = select_deals(deals, {**scope, 'overdue': '1'}, today)

    def breakdown(key, choices, items, value_of, **filters):
        """One row per value that occurs, biggest first, the ones not recorded last."""
        labels = {**dict(choices), NOT_SET: ''}
        found = {value_of(item) or NOT_SET for item in items}
        rows = [{'key': value, 'label': labels.get(value, value), 'cell': scoped(**filters, **{key: value})}
                for value in found]
        return sorted(rows, key=lambda r: (r['key'] == NOT_SET, -r['cell']['count'], r['label']))

    currencies = sorted({deal.effective_currency for deal in open_deals if deal.expected_value})
    years = {deal.actual_close_date.year for deal in deals if not is_open(deal) and deal.actual_close_date}
    return {
        'as_of': today.isoformat(),
        'year': year,
        'years': sorted(years | {today.year, year}, reverse=True),
        'scope': scope,
        'visibility': _visibility(user),
        'totals': totals,
        'win_rate': round(totals['won']['count'] * 100 / decided) if decided else None,
        'won_previous': scoped(outcome=WON, **previous, **until),
        'won_previous_year': scoped(outcome=WON, **previous),
        'lines': [] if set(scope) & set(VIEW_KEYS) else [
            {'key': key, **figures({**scope, **line})} for key, line in LINES],
        'separate': [] if set(scope) & set(VIEW_KEYS) else [
            {'key': key, **figures({**scope, **line})} for key, line in SEPARATE_LINES],
        'stages': [{'stage': stage, 'cell': scoped(outcome=OPEN, stage=stage)}
                   for stage in Opportunity.OPEN_STAGES],
        'months': months,
        'lost_reasons': breakdown('reason', Opportunity.LOST_REASON_CHOICES, lost,
                                  lambda d: d.lost_reason, outcome=LOST, **closed),
        'industries': [] if 'industry' in scope else breakdown(
            'industry', Company.INDUSTRY_CHOICES, won, lambda d: d.company.industry, outcome=WON, **closed),
        'biggest': [{
            'currency': currency,
            'cell': scoped(outcome=OPEN, currency=currency),
            'deals': [deal_row(d, today) for d in _by_value(
                [d for d in open_deals if d.effective_currency == currency and d.expected_value])[:BIGGEST_LIMIT]],
        } for currency in currencies],
        'overdue': {
            'cell': scoped(overdue='1'),
            'deals': [deal_row(d, today) for d in _in_reading_order(late, {'overdue': '1'})[:OVERDUE_LIMIT]],
        },
        'no_follow_up': scoped(no_follow_up='1'),
        'undated': {'won': scoped(outcome=WON, undated='1'), 'lost': scoped(outcome=LOST, undated='1')},
        'via_partner': {
            'open': scoped(section=SALES, via_partner='1', outcome=OPEN),
            'won': scoped(section=SALES, via_partner='1', outcome=WON, **closed),
        },
        'kind_not_set': scoped(outcome=OPEN, kind=NOT_SET),
        'targets': _targets(user, scope, year, cell),
        'duplicates': (active := Opportunity.objects.visible_to(user).filter(is_active=True)).count()
        - active.counted().count(),
    }


# --- what an owner gets ----------------------------------------------------------------------
# Totals only (Norbert, 25 Dec 2026): sums, win rate and trends; no single deals, names, notes or
# activities. Everything below is written out by name, so a figure added to ``build_overview``
# stays out of an owner's answer until somebody adds it here.

FIGURE_KEYS = ('count', 'zones', 'zones_missing', 'values', 'value_missing')
# The tabs of the page. Any other combination is refused, so that nobody can narrow the totals
# down to one customer by filtering.
OWNER_VIEWS = ({}, *(filters for key, filters in LINES if key != NOT_SET))


def build_owner_totals(user, params, today):
    """The totals of ``build_overview``, without filters, deals, names, follow-ups or industries.

    Raises PermissionError for anything but a year and one of the page's tabs.
    """
    view = {key: value for key, value in params.items() if key != 'year'}
    if view not in OWNER_VIEWS:
        raise PermissionError('The totals can be opened by year and by the tabs of the page only.')
    year = parse_year(params.get('year') or today.year)
    data = build_overview(user, view, year, today)

    def figure(cell):
        return cell and {key: cell[key] for key in FIGURE_KEYS}

    def line(row):
        out = {name: figure(row[name]) for name in ('open', 'won', 'lost', 'won_month') if name in row}
        return {'key': row['key'], **out} if 'key' in row else out

    return {
        **{key: data[key] for key in ('as_of', 'year', 'years', 'scope', 'win_rate', 'duplicates')},
        'visibility': 'totals',
        'totals': {**line(data['totals']), 'decided': figure(data['totals']['decided'])},
        'won_previous': figure(data['won_previous']),
        'won_previous_year': figure(data['won_previous_year']),
        'previous_until': data['won_previous']['filters'].get('closed_until'),
        'lines': [line(row) for row in data['lines']],
        'separate': [line(row) for row in data['separate']],
        'stages': [{'stage': row['stage'], 'cell': figure(row['cell'])} for row in data['stages']],
        'months': [{'month': row['month'], 'current': figure(row['current']), 'previous': figure(row['previous'])}
                   for row in data['months']],
        'lost_reasons': _listed_reasons(data['lost_reasons'], figure),
        'undated': {name: figure(data['undated'][name]) for name in (WON, LOST)},
        'kind_not_set': figure(data['kind_not_set']),
        'targets': {'status': data['targets']['status'], 'rows': [
            {**{key: row[key] for key in ('entity', 'currency', 'months_set', 'target_value', 'target_deals')},
             'won': figure(row['won'])} for row in data['targets']['rows']]},
    }


def _listed_reasons(rows, figure):
    """The reasons of the fixed list. One written past the list could hold any text, so those share one row."""
    listed = [{'key': row['key'], 'label': row['label'], 'cell': figure(row['cell'])}
              for row in rows if row['key'] in _REASONS]
    others = [row['cell'] for row in rows if row['key'] not in _REASONS]
    if others:
        listed.append({'key': 'unlisted', 'label': 'Another reason', 'cell': _added_up(others)})
    return listed


def _added_up(cells):
    """Cells of different deals as one, each currency for itself."""
    totals = {}
    for value in (value for cell in cells for value in cell['values']):
        totals[value['currency']] = totals.get(value['currency'], Decimal('0')) + Decimal(value['total'])
    return {**{key: sum(cell[key] for cell in cells) for key in FIGURE_KEYS if key != 'values'},
            'values': [{'currency': c, 'total': str(totals[c])} for c in sorted(totals)]}
