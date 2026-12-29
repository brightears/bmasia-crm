"""What a reader does not see is not stored as the mail's text, nor is the older mail below it."""
import time

import pytest

from mail_capture.models import MailMessage
from mail_capture.parse import extract_body_text, html_to_text, sender_is_proven, strip_quoted
from mail_capture.sync import sync_mailbox
from mail_capture.tests.builders import factory_for, gmail_message, make_company, make_contact, make_mailbox, primed, recent

pytestmark = pytest.mark.django_db

SECRET = 'HIDDEN'


@pytest.mark.parametrize('markup', [
    '<div style="display:none">HIDDEN</div>', '<div style="DISPLAY : NONE !important">HIDDEN</div>',
    '<span style="font-size:0">HIDDEN</span>', '<span style="font-size:0px;color:#333">HIDDEN</span>',
    '<span style="font-size:1px">HIDDEN</span>', '<div style="font:0/0 a">HIDDEN</div>',
    '<div style="visibility:hidden">HIDDEN</div>', '<div style="opacity:0.0">HIDDEN</div>', '<p hidden>HIDDEN</p>',
    '<div style="max-height:0;overflow:hidden">HIDDEN</div>', '<div style="position:absolute;left:-9999px">HIDDEN</div>',
    '<font color="#FFFFFF">HIDDEN</font>', '<span style="color:rgba(1,1,1,0)">HIDDEN</span>',
    '<table bgcolor="#003366"><tr><td><font color="#036">HIDDEN</font></td></tr></table>',
    '<div style="display:none"><div>x</div><p><b>HIDDEN</b></p></div>', '<b><div style="display:none"></b>HIDDEN</div>',
    '<style>.x{color:red} p.gone, .x {display:none}</style><p class="big gone">HIDDEN</p>',
    '<style>#y{font-size:0}</style><p id="y">HIDDEN</p>', '<div style="display:/* x */none">HIDDEN</div>',
    '<div style="display:&#110;one">HIDDEN</div>', '<div style="display:none!important;display:block">HIDDEN</div>',
    '<template>HIDDEN</template>',
])
def test_hidden_text_is_left_out(markup):
    text = html_to_text(f'<p>Before</p>{markup}<p>After</p>')
    assert SECRET not in text and 'Before' in text and 'After' in text


@pytest.mark.parametrize('markup', [
    '<td style="font-size:0px"><div style="font-size:13px">SHOWN</div></td>',  # how newsletters close gaps
    '<td bgcolor="#003366"><font color="white">SHOWN</font></td>',
    '<style>.head{background:#003366}</style><div class="head"><span style="color:#fff">SHOWN</span></div>',
    '<style>@media (max-width:600px){.wide{display:none}}</style><div class="wide">SHOWN</div>',
    '<div style="visibility:hidden"><span style="visibility:visible">SHOWN</span></div>',
    '<div style="display:none">x</div>SHOWN', '<p style="display:none">x<p>SHOWN', '<br style="display:none">SHOWN',
    '<div style="opacity:0.9;font-size:.9em;color:#ffffee">SHOWN</div>', '<div style="overflow:hidden;width:100%">SHOWN</div>',
    '</div></b><b>SHOWN',
])
def test_text_that_can_be_seen_stays(markup):
    assert 'SHOWN' in html_to_text(markup)


def test_hostile_markup_costs_little_time():
    started = time.monotonic()
    for text in ('<b>' * 43000, '<i><div>' + '<b>' * 20000 + '</i>' * 20000, '<style>' + '.a{color:c}' * 12000,
                 '<style>' + 'a{' * 60000, '<a ' + 'x="' * 40000 + '>', '<p>x' * 30000, '<style>' + '/*' * 60000,
                 '<style>' * 18000, '<a style="' + 'color:b;' * 15000 + '">x'):
        html_to_text(text)
    assert time.monotonic() - started < 5


NEW = 'Thank you, that works.\n\nKind regards\nAnn'


@pytest.mark.parametrize('older', [
    'Von: Olaf Office <olaf@office.example.com>\nGesendet: Montag, 5. Januar 2026 10:00\nAn: Ann Sample\nBetreff: Musik',
    '*Von:* Olaf Office\n*Gesendet:* Montag, 5. Januar 2026 10:00\n*An:* Ann Sample',
    'From: Olaf Office\nSent: Monday, January 5, 2026 10:00 AM\nTo: Ann Sample\nSubject: Music',
    '**From:** Olaf Office\n**Sent:** Monday, January 5, 2026 10:00 AM\n**To:** Ann Sample',
    'จาก: Olaf Office\nส่ง: วันจันทร์ที่ 5 มกราคม 2569\nถึง: Ann Sample\nเรื่อง: เพลง',
    'Am Mo., 5. Jan. 2026 um 10:00 Uhr schrieb Olaf Office <olaf@office.example.com>:',
    'Am Mo., 5. Jan. 2026 um 10:00 Uhr schrieb Olaf Office <\nolaf@office.example.com>:',
    'On Mon, Jan 5, 2026 at 10:00 AM Olaf Office <olaf@office.example.com>\nwrote:',
    'เมื่อ จ. 5 ม.ค. 2026 เวลา 10:00 Olaf Office <olaf@office.example.com> เขียนว่า:',
    '-----Ursprüngliche Nachricht-----', '-----Original Message-----', '________________________________',
])
def test_the_older_mail_below_is_cut(older):
    assert strip_quoted(f'{NEW}\n\n{older}\n\nCall us at +66 2 111 2222.') == NEW


@pytest.mark.parametrize('text', [
    'Von: Montag bis Freitag ist die Lobby offen.\nDanke',
    'Am Montag kommt der Techniker.\nEr schrieb mir gestern.\nDanke',
    'On Monday we open.\nAnn wrote it down.\nThanks',
])
def test_ordinary_sentences_stay(text):
    assert strip_quoted(text) == text


def test_the_body_of_a_message_is_cleaned_of_both():
    eml = gmail_message('g1', 'ann@riverside.example.com', to=['x@ourco.example'], body='x')
    eml['payload'] = {'mimeType': 'text/html', 'body': {'data': _b64(
        '<p>Hello</p><div style="display:none">HIDDEN</div><b>Von:</b> Olaf<br><b>Gesendet:</b> Montag<br><b>An:</b> Ann<br>OLD')}}
    assert extract_body_text(eml['payload']) == 'Hello'


def _b64(text):
    import base64
    return base64.urlsafe_b64encode(text.encode()).decode()


# ------------------------------------------------------------------ who signed it


@pytest.mark.parametrize('sender, domains, proven', [
    ('ann@riverside.example.com', ['riverside.example.com'], True), ('ann@riverside.example.com', ['example.com'], True),
    ('ann@example.com', ['mail.example.com'], True), ('ann@example.com', ['other.example.org'], False),
    ('ann@example.com', ['com'], False), ('ann@example.co.th', ['co.th'], False), ('ann@example.com', [], False),
    ('ann@example.com', None, False), ('', ['example.com'], False), ('ann@example.com', [None, 5], False),
    ('ann@badriverside.example.com', ['riverside.example.com'], False),
])
def test_whose_signature_proves_the_sender(sender, domains, proven):
    assert sender_is_proven(sender, domains) is proven


@pytest.mark.parametrize('auth, stored', [
    (['mx.google.com; dkim=pass header.i=@riverside.example.com'], ['riverside.example.com']),
    (['mx.google.com; dkim=fail header.d=riverside.example.com'], []),
    (['forged.example.org; dkim=pass header.d=riverside.example.com'], []), ([], []),
])
def test_the_result_is_stored_with_the_message(capture_on, auth, stored):
    mailbox = make_mailbox()
    make_contact(make_company('Example Riverside'), 'ann@riverside.example.com')
    client = primed(mailbox)
    client.add_message(gmail_message('g1', 'ann@riverside.example.com', to=[mailbox.email], date=recent(),
                                     extra=[('Authentication-Results', value) for value in auth]))
    sync_mailbox(mailbox.pk, factory_for(client))
    assert MailMessage.objects.get().dkim_pass_domains == stored
