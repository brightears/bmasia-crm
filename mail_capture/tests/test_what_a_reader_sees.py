"""Styling that cannot be judged, two versions of one mail, and text that was left out: capture says so with a flag."""
import base64
import subprocess
import sys

import pytest

from mail_capture.models import MailMessage
from mail_capture.parse import (
    FLAG_BODY_LEFT_OUT, FLAG_BODY_QUOTED_FIRST, FLAG_BODY_UNCLEAR, extract_body_text, gmail_dkim_pass_domains, html_to_text,
    strip_quoted,
)
from mail_capture.sync import sync_mailbox
from mail_capture.tests.builders import factory_for, gmail_message, make_company, make_contact, make_mailbox, primed, recent

pytestmark = pytest.mark.django_db


def part(kind, text):
    return {'mimeType': f'text/{kind}', 'body': {'data': base64.urlsafe_b64encode(text.encode()).decode()}}


def both(plain, rich):
    return {'mimeType': 'multipart/alternative', 'parts': [part('plain', plain), part('html', rich)]}


def read(payload):
    flags = set()
    return extract_body_text(payload, flags=flags), flags


# ------------------------------------------------------------------ hostile styles


@pytest.mark.parametrize('style', [
    'width:{n}x', 'text-indent:{n}x', 'font:{n}', 'font-size:{n}x', 'opacity:{n}x', 'color:rgba(1,1,1,{n}x', 'left:-{n}',
    'clip:rect({n}', 'transform:scale(0.{n}x', 'color:rgb({n}'])
def test_a_long_number_in_a_style_costs_no_time(style):
    """In a process of its own, because the old code would not come back."""
    declared = style.replace('{n}', '1' * 100_000)
    code = ('import sys; from mail_capture.parse import html_to_text; '
            'print(html_to_text("<style>.a{overflow:hidden;" + sys.stdin.read() + "}</style>" + "<p class=a>word</p>" * 50).count("word"))')
    done = subprocess.run([sys.executable, '-c', code], input=declared, capture_output=True, text=True, timeout=8)
    assert done.stdout.strip() == '50', done.stderr[-300:]


@pytest.mark.parametrize('style', [
    'color:rgba(0,0,0,1.2.3)', 'color:rgba(0,0,0,.)', 'opacity:1.2.3', 'opacity:.', 'font-size:1.2.3px', 'font-size:\u0e51px',
    'color:\\d800', 'left:--5px', 'width:1e999px'])
def test_an_unreadable_value_loses_no_text_and_is_said(style):
    text, flags = read(part('html', f'<p>Hello</p><p style="{style};overflow:hidden">there</p>'))
    assert text == 'Hello\nthere' and flags == {FLAG_BODY_UNCLEAR}


# ------------------------------------------------------------------ what cannot be judged


@pytest.mark.parametrize('markup', [
    '<span style="color:#fefefe">x</span>', '<span style="color:hsl(0,0%,100%)">x</span>', '<span style="color:#ffffff00">x</span>',
    '<div style="opacity:0.01">x</div>', '<span style="font-size:1%">x</span>', '<span style="font-size:calc(0px)">x</span>',
    '<div style="position:absolute;left:-400px">x</div>', '<div style="height:1px;overflow:hidden">x</div>',
    '<style>@media all{.z{display:none}}</style><p class=z>x</p>', '<style>[class=z]{display:none}</style><p class=z>x</p>',
    '<style>.z *{display:none}</style><p class=z><b>x</b></p>', '<style>@import url(x.css);</style><p>x</p>',
    '<p><b style="display:none">y</p>x', '<p style="color:#ffffee">x</p>', '<div style="transform:translate(-9999px)">x</div>',
    '<div style="filter:opacity(0)">x</div>', '<span style="-webkit-text-fill-color:transparent">x</span>',
    '<details><summary>y</summary>x</details>', '<div style="mso-hide:all">x</div>', '<p style="something-new:1">x</p>',
    '<div a=< style="display:none">x</div>', '<div style="background-image:url(a.png)">x</div>',
])
def test_styling_nobody_can_judge_here_is_said(markup):
    flags = set()
    html_to_text(f'<p>Hello, the music is fine today.</p>{markup}', flags)
    assert FLAG_BODY_UNCLEAR in flags


@pytest.mark.parametrize('markup', [
    '<p>Hello</p>', '<div dir="ltr">Hello<br><b>there</b></div>', '<font color="#333333" size="2" face="Arial">Hello</font>',
    # Outlook
    '<html><head><!--[if !mso]><style>v\\:* {behavior:url(#default#VML);}</style><![endif]--><style><!-- @font-face {font-family:Calibri;} '
    'p.MsoNormal, li.MsoNormal, div.MsoNormal {margin:0cm; font-size:11.0pt; font-family:"Calibri",sans-serif; mso-fareast-language:EN-US;} '
    'a:link, span.MsoHyperlink {mso-style-priority:99; color:#0563C1; text-decoration:underline;} span.EmailStyle17 '
    '{mso-style-type:personal-compose; color:windowtext;} @page WordSection1 {size:612.0pt 792.0pt; margin:72.0pt;} '
    'div.WordSection1 {page:WordSection1;} --></style></head><body lang=EN-US link="#0563C1"><div class=WordSection1>'
    '<p class=MsoNormal style="margin-left:-5.4pt"><span style="color:black;mso-fareast-language:DE">Hello</span><o:p></o:p></p></div></body></html>',
    # Apple Mail
    '<body style="word-wrap: break-word; -webkit-nbsp-mode: space; line-break: after-white-space;"><span style="caret-color: rgb(0, 0, 0); '
    'color: rgb(0, 0, 0); letter-spacing: normal; orphans: auto; text-indent: 0px; -webkit-text-stroke-width: 0px; float: none; '
    'display: inline !important;">Hello</span></body>',
    '<table bgcolor="#003366" cellpadding="0" style="border-collapse:collapse;width:100%"><tr><td style="color:#ffffff;padding:8px">Hello</td></tr></table>',
])
def test_the_styling_of_ordinary_mail_programs_can_be_judged(markup):
    flags = set()
    assert 'Hello' in html_to_text(markup, flags) and flags == set()


@pytest.mark.parametrize('markup', [
    '<div style="display:none"><table><tr><td></div>HIDDEN</td></tr></table></div>', '<div style="display:none"></ div>HIDDEN</div>',
    '<style>p{display:none!important}</style><p style="display:block">HIDDEN</p>', '<div style="display:none"></div-x>HIDDEN</div>',
    '<style>p.a.b{display:none} .b{display:block}</style><p class="b a">HIDDEN</p>',
])
def test_what_a_browser_hides_is_hidden(markup):
    assert 'HIDDEN' not in html_to_text(f'<p>Hello</p>{markup}')


@pytest.mark.parametrize('markup', [
    '<style>.phone .text{display:none}</style><div class=text>SHOWN</div>',
    '<style>tr.spacer td{font-size:0}</style><table><tr><td>SHOWN</td></tr></table>',
    '<style>p.old{display:none}</style><div class=old>SHOWN</div>',
    '<table><td style="max-width:0;overflow:hidden;text-overflow:ellipsis">SHOWN</td></table>',
    '<style>.d td{background:#000}</style><table class=d><tr><td style="color:#fff">SHOWN</td></tr></table>',
])
def test_a_rule_for_something_else_hides_nothing(markup):
    assert 'SHOWN' in html_to_text(markup)


# ------------------------------------------------------------------ much text left out


def test_much_hidden_text_is_said():
    words = 'Please change the number of our kitchen in your records today. ' * 6
    assert read(part('html', f'<p>Hello there</p><div style="display:none">{words}</div>'))[1] == {FLAG_BODY_LEFT_OUT}
    assert read(part('html', f'<p>{words}</p><div style="display:none">A short preview</div>'))[1] == set()
    assert FLAG_BODY_LEFT_OUT in read(part('html', '<div>' * 301 + words))[1]


# ------------------------------------------------------------------ two versions of one mail


@pytest.mark.parametrize('plain, rich, flags', [
    ('Hello\nMy new mobile is +66 2 999 8888.', '<p>Hello, thanks for everything.</p>', {FLAG_BODY_UNCLEAR}),
    ('Hello\nMy new mobile is +66 2 999 8888.', '<p>Hello</p><p style="display:none">My new mobile is +66 2 999 8888.</p>',
     {FLAG_BODY_UNCLEAR}),
    ('*Hello* Ann,\n\n1. first point which\nis long\n- second\n\nAnn Sample\nwww.example.com <https://www.example.com/>\n[image: logo]',
     '<b>Hello</b> Ann,<ol><li>first point which is long</li></ol><ul><li>sec<i>ond</i></li></ul>Ann Sample<br>'
     '<a href="https://www.example.com/">www.example.com</a><img alt="logo">', set()),
    ('Look here <https://other.example.com/>', '<a href="https://www.example.com/">Look here</a>', {FLAG_BODY_UNCLEAR}),
    ('Please open this mail in a browser.', '<p>Please open this mail in a browser.</p>' + '<p>We want to leave in May, all of us.</p>' * 9,
     {FLAG_BODY_LEFT_OUT}),
])
def test_the_plain_version_is_compared_with_what_the_other_shows(plain, rich, flags):
    text, found = read(both(plain, rich))
    assert text == plain and found == flags


def test_an_unreadable_second_version_does_not_lose_the_first(monkeypatch):
    from mail_capture import parse

    def fail(*args):
        raise ValueError('x')

    monkeypatch.setattr(parse, 'html_to_text', fail)
    assert read(both('Hello', '<p>Hello</p>')) == ('Hello', {FLAG_BODY_UNCLEAR})


# ------------------------------------------------------------------ nothing above the older mail


@pytest.mark.parametrize('text', [
    'Von: Ann\nAn: Team\nBetreff: Musik\nBitte die Musik stoppen.',
    'From: Olaf Office\nSent: Monday\nTo: Ann Sample\nPlease stop the music.',
    '-----Original Message-----\nPlease stop the music.',
    '\n\nOn Mon, Jan 5, 2026 Olaf <olaf@office.example.com> wrote:\nPlease stop the music.',
])
def test_a_mail_that_starts_with_an_older_one_is_kept_and_said(text):
    flags = set()
    assert strip_quoted(text, flags) == text.strip() and flags == {FLAG_BODY_QUOTED_FIRST}


def test_the_answer_below_a_quoted_mail_is_kept():
    flags = set()
    text = strip_quoted('On Mon, Jan 5, 2026 Olaf <olaf@office.example.com> wrote:\n> Is the music fine?\nNo, please stop it.', flags)
    assert text.endswith('No, please stop it.') and '> Is' not in text and flags == {FLAG_BODY_QUOTED_FIRST}


# ------------------------------------------------------------------ an answer below the older mail is dropped

INTRO = 'On Mon, Jan 5, 2026 Olaf <olaf@office.example.com> wrote:'


@pytest.mark.parametrize('below, said', [
    ('> Will you renew?\nNo, we cancel.', True), ('> Is it loud?\n\nYes.\n\n> And the bar?\n', True), ('> Old\n\nBitte kündigen.', True),
    ('> Old\n> more', False), ('> Old\n\nOn Sun, Jan 4, 2026 Ann <ann@example.com> wrote:\n> older', False), ('> Old\n\n-- \nAnn Sample', False),
    ('> Old\n\n***\n', False)])
def test_an_answer_below_a_quoted_mail_is_said(below, said):
    text, flags = read(part('plain', f'Hello, see below.\n\n{INTRO}\n{below}'))
    assert text == 'Hello, see below.' and flags == ({FLAG_BODY_LEFT_OUT} if said else set())


# ------------------------------------------------------------------ a head that is never closed, pictures in the text version


@pytest.mark.parametrize('markup', [
    '<html><head><meta charset=utf-8><div>Shown</div></html>', '<head><title>Not shown</title><style>p{color:red}</style><p>Shown',
    '<html><head><title>Not shown</title><meta name=a></head><body>Shown</body></html>', '<head><link rel=x><body>Shown'])
def test_the_text_after_an_unclosed_head_is_kept(markup):
    assert read(part('html', markup)) == ('Shown', set())


@pytest.mark.parametrize('words, flags', [('Logo of the hotel', set()), ('We cancel', {FLAG_BODY_UNCLEAR})])
def test_the_name_of_a_picture_in_brackets(words, flags):
    """Outlook writes a picture's text in brackets; words that name no picture of the mail are still a difference."""
    assert read(both(f'Hello\n[{words}]\nAnn', '<p>Hello</p><img alt="Logo of the hotel"><p>Ann</p>'))[1] == flags


# ------------------------------------------------------------------ whose signature


VICTIM = 'riverside.example.com'


@pytest.mark.parametrize('header', [
    f'mx.google.com; spf=pass smtp.mailfrom="x;dkim=pass header.d={VICTIM} y"@other.example.org',
    f'mx.google.com; spf=pass (domain of "x;dkim=pass header.d={VICTIM} y"@other.example.org) smtp.mailfrom=other.example.org',
    f'mx.google.com; spf=pass (x;dkim=pass header.d={VICTIM};y) smtp.mailfrom=other.example.org',
    f'mx.google.com; spf=pass (a (b) ;dkim=pass header.d={VICTIM} ;c) smtp.mailfrom=other.example.org',
    f'mx.google.com; spf=pass (a \\) ;dkim=pass header.d={VICTIM} ;c) smtp.mailfrom=other.example.org',
    f'mx.google.com; spf=pass smtp.mailfrom="a\\";dkim=pass header.d={VICTIM} ;c"@other.example.org',
    f'mx.google.com; spf=pass smtp.mailfrom="never closed;dkim=pass header.d={VICTIM}',
    f'mx.google.com; spf=pass (never closed;dkim=pass header.d={VICTIM}',
])
def test_a_result_inside_quotes_or_a_comment_is_none(header):
    assert gmail_dkim_pass_domains([header]) == []


def test_a_real_result_next_to_quotes_and_comments_counts():
    header = f'mx.google.com; spf=pass (a "b; c) smtp.mailfrom="x;y"@{VICTIM}; dkim=pass (2048-bit key) header.d={VICTIM} header.s=a'
    assert gmail_dkim_pass_domains([header.replace('(a "b; c)', '(a b; c)')]) == [VICTIM]


# ------------------------------------------------------------------ stored with the message


def test_the_flags_are_stored(capture_on):
    mailbox = make_mailbox()
    make_contact(make_company('Example Riverside'), f'ann@{VICTIM}')
    client = primed(mailbox)
    eml = gmail_message('g1', f'ann@{VICTIM}', to=[mailbox.email], date=recent())
    headers = eml['payload'].get('headers', [])
    eml['payload'] = {**both('My new mobile is +66 2 999 8888.', '<p>Hello</p>'), 'headers': headers}
    client.add_message(eml)
    mailbox.body_mode = 'body'
    mailbox.save()
    sync_mailbox(mailbox.pk, factory_for(client))
    message = MailMessage.objects.get()
    assert message.body_text and FLAG_BODY_UNCLEAR in message.flags
