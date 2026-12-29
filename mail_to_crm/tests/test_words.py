"""The words of a mail, in both directions: what has to reach somebody, and ordinary mail that opens no case."""
import subprocess
import sys
import unicodedata

import pytest

from case_routing.models import RoutedCase
from mail_to_crm import runner
from mail_to_crm.reading import case_topic_for, says_cancel
from mail_to_crm.tests.conftest import ANN, MAILBOX
from mail_to_crm.tests.fake import FakeModel, answer, contact_change

ENDS = [
    # a call, a visit or a training in the same breath does not cover it up
    'We want to cancel, please call me.', 'Please cancel everything and call me on Monday.', 'We cancel as of May. Training was fine.',
    'Hi team, after the visit we decided to cancel from May.', 'Please cancel the meeting and the service.', 'Cancel our service call me',
    # wrapped lines, other apostrophes, letters in two parts
    'We do not want to\ncontinue the service.', 'We decided to stop\nthe service in March.', 'We will not\nrenew.', 'We don’t want to renew.',
    unicodedata.normalize('NFD', 'Wir kündigen zum 31. März.'),
    # giving notice, stopping, pausing, reducing
    'We hereby give notice for the end of June.', 'We will not be able to renew next year.', 'Please stop the music from May.',
    'Please stop everything from May.', 'We are leaving your service.', 'We ended our subscription.', 'Please deactivate our account.',
    'We are switching to another provider in May.', 'We are closing the restaurant for good on 31 March.', 'We no longer need it.',
    'We do not wish to proceed.', 'We would like to end our cooperation.', 'Please pause the service for June.',
    'Please put the service on hold.', 'We would like to reduce to two zones.', 'Please remove two zones.', 'Please take the pool bar off our plan.',
    'Wir hören Ende März auf.', 'Wir möchten Ende März aussteigen.', 'Bitte die Musik ab Mai abstellen.', 'Wir brauchen den Dienst nicht mehr.',
    'Vertragskündigung', 'Sonderkündigung zum Mai', 'Bitte pausieren.', 'Bitte schließen Sie unser Konto.',
    'ขอหยุดบริการค่ะ', 'ขอหยุดใช้เพลงค่ะ', 'ไม่ต้องการใช้ต่อค่ะ', 'ไม่ต่อแล้วค่ะ', 'ขอยุติการใช้บริการ', 'ขอบอกเลิก', 'ร้านจะปิดกิจการสิ้นเดือนนี้', 'ขอลดโซน',
    # below a greeting, and next to the standard text
    'Best regards\nAnn\nPS we cancel, see www.example.com', 'This message is confidential and we cancel the service.',
]
PRICES = [
    'Please send a quotation.', 'Please send us a quote for three zones.', 'Please send your offer.', 'We expect 15% off.', 'It is too expensive.',
    '12000/zone is fine.', '12,000.- per zone', 'We accept 12,000 a zone.', 'We pay 12k per month.', 'twelve thousand baht is fine for us.',
    'Bt 12,000 is accepted.', 'What is your best rate?', 'Bitte ein Angebot für drei Zonen.', 'Das ist uns zu teuer.', 'Der Monatspreis ist ok.',
    '12.000 im Monat ist ok.', 'ขอใบเสนอราคาค่ะ', '12,000 ต่อโซน ตกลงค่ะ', 'หนึ่งหมื่นสองพันบาท', 'ค่าบริการแพงไป',
    'Best regards\nAnn\nwww.example.com now THB 12,000',
]
RECORDS = ['Please delete our data.', 'Please delete the song and our account.', 'Please delete Ann from your list.', 'Bitte unsere Daten löschen.']
ORDINARY = [
    # what stands below a mail
    'Thanks, all good.\n\nThis email is confidential. If you are not the intended recipient, please delete it.',
    'Danke!\n\nDiese E-Mail ist vertraulich. Bitte löschen Sie sie.', 'Thanks. Please notify us and delete this message and all copies.',
    'Hi\n\nThis message does not constitute a binding agreement or contract.', 'Best regards\nAnn Sample\nBest rates on www.example.com',
    'Thank you.\n\nAnn Sample\nAccounts Payable\nVAT 0105550000000',
    # delete, merge, renew, receipt, rate, paid, number + a
    'The delete button on the player does not work.', 'Please delete the song X from the playlist.', 'Bitte den Song löschen.',
    'Please merge the two playlists.', 'Please renew the playlist for spring.', 'I renewed the playlist.', 'Please confirm receipt.',
    'I confirm receipt of your mail.', 'At what rate does the volume go up?', 'We paid a visit to the lobby yesterday, the music is great.',
    'He has 100 a day.', 'Room 1200 a guest complained about the volume.', 'The music is worth a hundred a day!',
    # other things that end
    'We have to cancel the meeting on Friday.', 'Please cancel my visit. The music is fine.', 'Please cancel the update of the player.',
    'We have noise cancelling speakers.', 'We cancelled the event on Friday, so no DJ music please.',
    'The Christmas party is cancelled, please switch back to the normal playlist.', 'The music stopped at the end of the service in the restaurant.',
    'Dinner service ends at ten, please play softer music then.', 'Our pool bar closes for service at 22:00.', 'Please pause the music during the speech.',
    'Please reduce the volume in zone 2.', 'Please remove the song from zone 2.', 'Bitte die Weihnachtsmusik beenden.', 'Die Ankündigung kam an.',
    'ยกเลิกเพลงนี้ค่ะ', 'Please unsubscribe my colleague from the newsletter.',
    # words that only look alike
    'Our budget hotel next door likes your music.', 'Room rates page needs music.', 'Free of cost, thank you.', 'At all costs keep the jazz.',
    'Zone 2 costs us nerves.', 'Our contractor will install the speaker.', 'The price of coffee is up, haha.', 'Rechnungswesen Ann Sample',
    'Overdue thanks to your team!', 'วันนี้เพลงดีมากค่ะ',
]


@pytest.mark.parametrize('text', ENDS)
def test_an_end_a_pause_or_less_is_seen(text):
    assert says_cancel(text) and case_topic_for(text) == 'renewal'


@pytest.mark.parametrize('text', PRICES)
def test_a_price_is_seen(text):
    assert case_topic_for(text) == 'sales'


@pytest.mark.parametrize('text', RECORDS)
def test_deleting_is_seen(text):
    assert case_topic_for(text) == 'unclear'


@pytest.mark.parametrize('text', ORDINARY)
def test_ordinary_words_open_no_case(text):
    assert case_topic_for(text) == ''


@pytest.mark.parametrize('text', ["'this message ' * 5000", "'end the our ' * 5500", "'1' * 65000", "'cancel the my ' * 4600",
                                  "'this message is intended ' * 2600", "chr(0x0e44) * 65000", "'u' + chr(0x308) * 64000"])
def test_no_text_takes_long(text):
    code = ("import os, django; os.environ['DJANGO_SETTINGS_MODULE'] = 'bmasia_crm.settings'; django.setup(); "
            f'from mail_to_crm.words import case_topic_for; case_topic_for({text})')
    subprocess.run([sys.executable, '-W', 'ignore', '-c', code], check=True, timeout=25, capture_output=True)


# ------------------------------------------------------------------ in a run


@pytest.mark.parametrize('body, cases', [('We want to cancel, please call me.', 1), (ORDINARY[0], 0), ('Please confirm receipt.', 0)])
def test_the_case_and_the_click_go_together(ready, mail, ann, body, cases):
    quote = 'My mobile is +66 2 111 2222.'
    mail(f'{quote}\n\n{body}')
    run = runner.run(FakeModel(answer(contact_changes=[contact_change('mobile', '+66 2 111 2222', quote)])))
    assert (run.cases_opened, run.changes_waiting, run.changes_applied) == (cases, cases, 1 - cases), run.codes


@pytest.mark.parametrize('body', ['We confirm your cancellation.', 'Our new price is THB 12,000 per zone.'])
def test_our_own_mail_opens_no_case_for_its_words(ready, mail, body):
    mail(body, direction='outbound', sender=MAILBOX, to=(ANN,))
    run = runner.run(FakeModel())
    assert (run.messages_done, run.cases_opened) == (1, 0) and not RoutedCase.objects.exists()
