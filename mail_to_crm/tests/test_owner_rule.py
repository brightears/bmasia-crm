"""All but money: what a mail says in words waits for a person, and nothing about money or a contract is only a note."""
import pytest

from agent_inbox.models import ChangeProposal
from agent_inbox.serializers import ChangeProposalSerializer
from case_routing.models import CaseEvidence, RoutedCase
from case_routing.services import CaseSource, open_or_update_case
from crm_app.models import Task
from mail_to_crm import runner
from mail_to_crm.reading import MONEY_OR_CONTRACT, SCHEMA, SYSTEM
from mail_to_crm.tests.fake import FakeModel, about, answer, case, note, task

# None of these is caught by a word list, and none has to be.
SENTENCES = [
    'Wir sind ab dem 31. März nicht mehr dabei.',
    'Wir haben uns auf zwölftausend geeinigt.',
    'We commit for three years until 2029.',
    'Please switch the music off for good from May.',
    'สิ้นเดือนนี้พอแล้วค่ะ',
    'Please remove Ben from your list.',
    'We open a second pool in spring.',
]


def read(**lists):
    return runner.run(FakeModel(answer(**lists)))


@pytest.mark.parametrize('sentence', SENTENCES)
def test_a_note_and_a_task_wait_for_a_click(ready, mail, company, sentence):
    mail(sentence)
    run = read(notes=[note('They are happy with everything.', sentence)], tasks=[task('Send flowers', sentence)])
    assert (run.changes_applied, run.changes_waiting) == (0, 2), run.codes
    company.refresh_from_db()
    assert not company.notes and Task.objects.count() == 0
    for row in ChangeProposal.objects.all():
        assert (row.status, row.wait_code) == ('proposed', 'click_requested')
        # the reviewer sees what the mail says, not only what the model made of it, and why it waits
        shown = ChangeProposalSerializer(row).data
        assert shown['evidence_quote'] == sentence and 'nothing can check' in shown['wait_detail']


@pytest.mark.parametrize('sentence, topic', [
    ('Wir kündigen zum 31. März.', 'renewal'), ('ขอไม่ใช้บริการต่อค่ะ', 'renewal'), ('Wir haben uns auf 12.000 pro Zone geeinigt.', 'sales'),
    ('We agreed on twelve thousand per zone.', 'sales'), ('It is 12,000 per zone per year.', 'sales')])
def test_what_the_word_list_does_catch_is_a_case_and_no_note(ready, mail, company, sentence, topic):
    mail(sentence)
    run = read(notes=[note('They are happy with everything.', sentence)], tasks=[task('Send flowers', sentence)])
    assert (run.changes_applied, run.changes_waiting) == (0, 0), run.codes
    assert RoutedCase.objects.get().topic == topic
    company.refresh_from_db()
    assert not company.notes and not Task.objects.exists()


def test_the_question_is_asked_about_every_mail():
    assert SCHEMA['properties']['money_or_contract']['properties']['answer']['enum'] == ['no', *MONEY_OR_CONTRACT]
    assert 'money_or_contract' in SCHEMA['required']
    assert all(word in SYSTEM for word in ('money_or_contract', 'whatever language', *MONEY_OR_CONTRACT))


@pytest.mark.parametrize('said, topic', [('cancel_or_end', 'renewal'), ('fewer_zones', 'renewal'),
                                         ('contract_terms', 'renewal'), ('price', 'sales'), ('unsure', 'unclear')])
def test_everything_but_a_plain_no_opens_a_case(ready, mail, said, topic):
    sentence = 'Wir sind ab dem 31. März nicht mehr dabei.'
    mail(sentence)
    run = read(money_or_contract=about(said, 'They leave at the end of March.', sentence), notes=[note('A date.', sentence)])
    assert (run.cases_opened, run.changes_applied, run.changes_waiting) == (1, 0, 1)
    row = CaseEvidence.objects.get()
    assert (row.topic, row.quote) == (topic, sentence)
    assert MONEY_OR_CONTRACT[said][1] in row.summary and 'They leave at the end of March.' in row.summary


@pytest.mark.parametrize('broken', [
    about('cancel_or_end', '', 'These words are not in the mail.'), about('unsure'), about('perhaps'), {}, None, 'no'])
def test_a_doubtful_answer_opens_a_case_too(ready, mail, broken):
    mail('Wir kündigen zum 31. März.')
    assert read(money_or_contract=broken).cases_opened == 1
    assert CaseEvidence.objects.get().quote == ''


def test_a_plain_no_opens_none(ready, mail):
    mail('Thank you, all good here.')
    run = read()
    assert run.codes == {'no_findings': 1} and RoutedCase.objects.count() == 0


def test_an_answer_without_the_question_is_not_accepted(ready, mail):
    mail('Wir kündigen zum 31. März.')
    data = answer()
    del data['money_or_contract']
    assert runner.run(FakeModel(data)).codes == {'answer_not_usable': 1}


def test_the_model_said_it_twice_and_it_is_one_case(ready, mail):
    sentence = 'We want to cancel the music service.'
    mail(sentence)
    run = read(money_or_contract=about('cancel_or_end', 'Second wording.', sentence),
               cases=[case('renewal', 'They want to cancel.', sentence)])
    assert run.cases_opened == 1
    summary = CaseEvidence.objects.get().summary
    assert 'They want to cancel.' in summary and 'Second wording.' not in summary


# ------------------------------------------------------------------ a clearer finding after an unclear one


SENTENCE = 'We want to cancel the music service.'


def unclear_first(user, message, company):
    return open_or_update_case(actor=user, company=company, topic='unclear', subject='Somebody has to look', summary='x',
                               source=CaseSource('gmail', message.rfc_message_id))


@pytest.mark.parametrize('closed', [False, True])
def test_a_clearer_finding_does_not_vanish_behind_an_unclear_case(ready, people, mail, company, closed):
    from case_routing.services import resolve_case
    message = mail(SENTENCE)
    first = unclear_first(ready, message, company)
    if closed:
        resolve_case(first.case, actor=people['unclear'], note='Nothing to do.')
    run = read(cases=[case('renewal', 'They want to cancel.', SENTENCE)])
    assert run.cases_opened == 1, run.codes
    found = RoutedCase.objects.get(topic='renewal')
    assert found.person == people['renewal'] and found.evidence.get().quote == SENTENCE
    # and reading it a third time adds nothing
    runner.MailReadState.objects.all().delete()
    run = read(cases=[case('renewal', 'They want to cancel.', SENTENCE)])
    assert (run.cases_opened, run.cases_updated, RoutedCase.objects.count()) == (0, 0, 2)
