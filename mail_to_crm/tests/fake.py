"""A model that answers what the test tells it, and helpers to write such answers."""
from decimal import Decimal

from mail_to_crm.claude_model import Answer
from mail_to_crm.reading import SCHEMA

COST = Decimal('0.03')
HIGHEST = Decimal('0.10')


def about(answer, summary='', quote=''):
    return {'answer': answer, 'summary': summary, 'quote': quote}


def answer(**lists):
    return {**{name: [] for name in SCHEMA['properties']}, 'money_or_contract': about('no'), **lists}


def case(topic, summary, quote, urgency='medium'):
    return {'topic': topic, 'summary': summary, 'urgency': urgency, 'quote': quote}


def contact_change(field, value, quote, contact='c1'):
    return {'contact': contact, 'field': field, 'value': value, 'quote': quote}


def new_contact(name, email, quote, **more):
    return {'name': name, 'email': email, 'phone': '', 'mobile': '', 'title': '', 'department': '', **more, 'quote': quote}


def note(text, quote, about=''):
    return {'about': about, 'text': text, 'quote': quote}


def task(title, quote, description='', due_date='', type='Follow-up'):
    return {'title': title, 'description': description, 'due_date': due_date, 'type': type, 'quote': quote}


def deal_step(quote, stage='unchanged', follow_up_date='', deal='d1'):
    return {'deal': deal, 'stage': stage, 'follow_up_date': follow_up_date, 'quote': quote}


class FakeModel:
    """Gives the answers one after the other: data, an exception to raise, or a function of the input.
    The last one is repeated. ``seen`` holds every text it was given."""

    def __init__(self, *answers):
        self.answers = list(answers) or [answer()]
        self.seen = []

    def highest_cost(self, system, text, schema):
        return HIGHEST

    def read(self, system, text, schema):
        self.seen.append(text)
        given = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if callable(given) and not isinstance(given, type):
            given = given(text)
        if isinstance(given, BaseException):
            raise given
        return Answer(given, 1000, 200, COST)


class NoModel(FakeModel):
    """For messages that must never reach a model."""

    def read(self, system, text, schema):
        raise AssertionError('the model was asked')
