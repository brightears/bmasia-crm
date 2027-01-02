"""The difference between two reports of one account, in plain words."""
from __future__ import annotations

from beat_breeze_link.models import SELF_SIGNUP_ORIGINS
from beat_breeze_link.payload import line

NAMED = 5
PLAN_WORDS = {'contract': 'contract', 'trial': 'free trial', 'subscription': 'card subscription',
              'partner': 'through a partner', 'legacy_trial': 'free trial', 'none': 'no plan'}
STATE_WORDS = {'not_live': 'not live yet', 'pre_opening': 'opening soon', 'trial': 'on trial', 'live': 'live',
               'past_due': 'payment overdue', 'ending': 'past its end date, still playing', 'ended': 'ended'}


def day(value) -> str:
    return f'{value.day} {value:%b %Y}' if value else 'no date'


def count(number, noun='zone') -> str:
    return f'{number} {noun}{"" if number == 1 else "s"}'


def zone_name(zone) -> str:
    return f"{zone['name']} ({zone['location']})" if zone['location'] else zone['name']


def _listed(names) -> str:
    more = len(names) - NAMED
    return ', '.join(names[:NAMED]) + (f' and {more} more' if more > 0 else '')


def plan_words(row) -> str:
    return f"{PLAN_WORDS[row['plan']]}, {STATE_WORDS[row['state']]}"


def new_account(row) -> tuple[str, str]:
    signed_up = row['origin'] in SELF_SIGNUP_ORIGINS
    how = 'Signed up for Beat Breeze online' if signed_up else 'Account created in Beat Breeze'
    return ('signed_up' if signed_up else 'account_added',
            f"{how}: {plan_words(row)}, {count(len(row['zones']))}")


def between(old, new) -> list[tuple[str, str]]:
    """(kind, summary) for each thing that changed. ``old`` and ``new`` have the fields of payload.read."""
    found = []
    if old['name'] != new['name']:
        found.append(('renamed', f"Renamed from {old['name']} to {new['name']}"))
    before, after = ({zone['id']: zone for zone in row['zones']} for row in (old, new))
    added = [zone_name(zone) for pk, zone in after.items() if pk not in before]
    removed = [zone_name(zone) for pk, zone in before.items() if pk not in after]
    renamed = [f"{before[pk]['name']} is now {zone['name']}" for pk, zone in after.items()
               if pk in before and before[pk]['name'] != zone['name']]
    now = f'; {count(len(after))} now'
    if added:
        found.append(('zones_added', f'{count(len(added))} added: {_listed(added)}{now}'))
    if removed:
        found.append(('zones_removed', f'{count(len(removed))} removed: {_listed(removed)}{now}'))
    if renamed:
        found.append(('zones_renamed', f'{count(len(renamed))} renamed: {_listed(renamed)}'))
    if plan_words(old) != plan_words(new):
        found.append(('plan', f'Plan changed from “{plan_words(old)}” to “{plan_words(new)}”'))
    # A card subscription moves its date on with every payment; that is no news.
    if old['ends_on'] != new['ends_on'] and not old['plan'] == new['plan'] == 'subscription':
        found.append(('dates', f"End date changed from {day(old['ends_on'])} to {day(new['ends_on'])}"))
    if old['zones_allowed'] != new['zones_allowed'] and None not in (old['zones_allowed'], new['zones_allowed']):
        found.append(('zones_allowed',
                      f"Plan changed from {count(old['zones_allowed'])} to {count(new['zones_allowed'])}"))
    return [(kind, line(text, 400)) for kind, text in found]
