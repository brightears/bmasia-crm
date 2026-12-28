"""Which rule places a case, and with whom.

Order: a rule for the company (nearest in its group first, a rule for the topic before one for
every topic), then the rule for the topic, then the rule for unclear cases. When the winning
rule has nobody active left, the case goes to the rule for unclear cases and not to the next
rule down: a company rule exists to keep its cases away from the topic rules.
"""
from __future__ import annotations

from dataclasses import dataclass

from case_routing.models import CaseRoutingRule
from case_routing.policy import TOPIC_CHOICES, TOPIC_TICKET, UNCLEAR

MAX_GROUP_DEPTH = 10
TOPIC_LABELS = dict(TOPIC_CHOICES)


class NoOwner(Exception):
    """No rule, not even the one for unclear cases, names an active account."""


@dataclass
class Route:
    rule: CaseRoutingRule
    agent: object
    person: object
    team: str
    tell_person: bool
    reason: str

    @property
    def holder(self):
        return self.agent or self.person


def _active(user):
    return user if user is not None and user.is_active else None


def _rules():
    return CaseRoutingRule.objects.filter(is_active=True).select_related('agent', 'person', 'company')


def _group(company):
    seen = []
    while company is not None and company.pk not in [c.pk for c in seen] and len(seen) < MAX_GROUP_DEPTH:
        seen.append(company)
        company = company.parent_company
    return seen


def matching_rule(company, topic):
    for member in _group(company):
        rules = {rule.topic: rule for rule in _rules().filter(company=member, topic__in=[topic, ''])}
        if rules:
            return rules.get(topic) or rules['']
    return _rules().filter(company__isnull=True, topic=topic).first()


def fallback_rule():
    return _rules().filter(company__isnull=True, topic=UNCLEAR).first()


def _team(rule, topic, holder):
    if rule.team:
        return rule.team
    if rule.company_id is None:
        return TOPIC_TICKET[rule.topic][1]
    # A company rule overrides the topic, so the topic's team would be the wrong one.
    from crm_app.models import User
    return holder.role if holder.role in dict(User.TEAM_CHOICES) else 'Admin'


def _place(rule, topic, reason, behind=None):
    agent, person = _active(rule.agent), _active(rule.person)
    if agent is None and person is None:
        return None
    tell_person = rule.tell_person
    if person is None and behind is not None and behind != agent:
        person, tell_person = behind, False  # someone hears when the agent does not answer
    return Route(rule, agent, person, _team(rule, topic, agent or person), tell_person, reason[:300])


def route(company, topic) -> Route:
    """Where a case about ``topic`` for ``company`` goes. Raises NoOwner."""
    fallback = fallback_rule()
    behind = _active(fallback.person) if fallback else None
    rule = matching_rule(company, topic)
    if rule is not None:
        if rule.is_fallback:
            reason = 'The topic is unclear, so it went to the person for unclear cases.'
        elif rule.company_id:
            covers = f'{TOPIC_LABELS[rule.topic].lower()} cases' if rule.topic else 'all cases'
            reason = f'Rule “{rule.name}”: {covers} for {rule.company.name}.'
        else:
            reason = f'Rule “{rule.name}”: {TOPIC_LABELS[topic].lower()} cases.'
        placed = _place(rule, topic, reason, behind)
        if placed:
            return placed
        why = f'Nobody on the rule “{rule.name}” has an active account'
    else:
        why = f'There is no rule for {TOPIC_LABELS[topic].lower()} cases'
    placed = _place(fallback, topic, f'{why}, so it went to the person for unclear cases.') if fallback else None
    if placed is None:
        raise NoOwner('No active account is set for unclear cases. An administrator needs to add the rule '
                      'for unclear cases before cases can be opened.')
    return placed


def setup_problems() -> list[str]:
    """What an administrator still has to fix, in plain words."""
    from case_routing.policy import NO_LINK_DETAIL, address_allowed, is_agent_account, link_base
    problems = [] if link_base() else [NO_LINK_DETAIL]
    rules = list(_rules())
    fallback = next((rule for rule in rules if rule.is_fallback), None)
    if fallback is None or _active(fallback.person) is None:
        problems.append('Add a rule for unclear cases with an active person. Without it no case can be opened '
                        'when another rule does not fit.')
    placed = {rule.topic for rule in rules if rule.company_id is None}
    missing = [label for value, label in TOPIC_CHOICES if value not in placed and value != UNCLEAR]
    if missing:
        problems.append(f'No rule yet for: {", ".join(missing)}. These go to the person for unclear cases.')
    for rule in rules:
        if _active(rule.agent) is None and _active(rule.person) is None:
            problems.append(f'“{rule.name}” names no active account.')
        if _active(rule.agent) and not is_agent_account(rule.agent):
            problems.append(f'“{rule.name}”: {rule.agent.username} is chosen as the agent but is not an agent '
                            'account. An agent gets no emails and fetches its cases itself. If a person uses '
                            'this account, choose it as the person instead.')
        person = _active(rule.person)
        if person and not address_allowed(person.email):
            problems.append(f'“{rule.name}”: the person has no email address on an allowed domain and '
                            'cannot be told.')
        if person and person.role == 'Finance':
            problems.append(f'“{rule.name}”: the Finance role cannot open the ticket page, so the link in '
                            'the email would not work for this person.')
    return problems
