"""Which subjects of an unknown address are kept: few, and never a cancellation less."""
import pytest

from mail_capture.models import UnmatchedSender
from mail_capture.sync import MAX_SAMPLES

from .builders import SALES, gmail_message, make_mailbox, primed, recent
from .test_review_fixes import run

pytestmark = pytest.mark.django_db


def kept(*subjects, told=()):
    """The subjects left after these mails, each captured in a run of its own."""
    mb = make_mailbox()
    client = primed(mb)
    for number, subject in enumerate(subjects):
        client.add_message(gmail_message(f'u{number}', 'x@unknown.test', [SALES], subject=subject,
                                         date=recent(len(subjects) - number), message_id=f'<u{number}@x.test>'))
        run(mb, client)
        row = UnmatchedSender.objects.get()
        if number in told:
            row.samples = [{**one, 'told': True} for one in row.samples]
            row.save()
    assert row.message_count == len(subjects) and len(row.samples) <= MAX_SAMPLES
    return [one['s'] for one in row.samples]


@pytest.mark.parametrize('place', range(6))
def test_a_cancellation_is_kept_wherever_it_comes(capture_on, place):
    subjects = [f'Hello {number}' for number in range(6)]
    subjects[place] = 'Please cancel our contract'
    assert 'Please cancel our contract' in kept(*subjects)


def test_otherwise_the_newest_are_kept(capture_on):
    assert kept('One', 'Two', 'Three', 'Four', 'Five') == ['Three', 'Four', 'Five']


def test_a_contract_weighs_more_than_money_and_money_more_than_the_rest(capture_on):
    assert kept('Invoice 1', 'Please cancel our contract', 'Invoice 2', 'Invoice 3', 'Hello', 'Invoice 4') == [
        'Please cancel our contract', 'Invoice 3', 'Invoice 4']


def test_what_was_named_already_makes_room_for_what_was_not(capture_on):
    subjects = ['We cancel, one', 'We cancel, two', 'We cancel, three', 'Hello', 'Invoice 1']
    assert kept(*subjects, told=(2,)) == ['We cancel, two', 'We cancel, three', 'Invoice 1']


def test_mail_read_backwards_keeps_the_newest_too(capture_on):
    mb = make_mailbox()
    client = primed(mb)
    for number in range(5):  # each one older than the one before
        client.add_message(gmail_message(f'u{number}', 'x@unknown.test', [SALES], subject=f'Hello {number}',
                                         date=recent(number + 1), message_id=f'<u{number}@x.test>'))
        run(mb, client)
    assert {one['s'] for one in UnmatchedSender.objects.get().samples} == {'Hello 0', 'Hello 1', 'Hello 2'}
