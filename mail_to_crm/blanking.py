"""Takes passwords, access codes, card and account numbers and keys out of a text.

Runs before the model sees a mail and before anything from it is stored, so what is taken out
is in no prompt, activity, change or case. When in doubt it takes out too much: a finding that
rests on a removed passage is dropped later. It works on patterns, so a secret written in an
unusual way ("the usual word plus 22") can stay.

A mail can be written to make a pattern slow. So runs of blanks are shortened first (``tidy``), and no
pattern may repeat something without an upper limit where it can start again at the next letter.
"""
import re

from agent_inbox.validation import REFUSED_FORMAT_CHARACTERS, has_control

REMOVED = '[removed]'

_SECRET = (r'(?:pass\s?words?|pass\s?codes?|pass\s?phrases?|passwd|pwd|p/w|pw|pin(?:\s?codes?|\s?numbers?)?|otp'
           r'|one[- ]time\s(?:codes?|passwords?|pins?)'
           r'|(?:verification|security|access|login|log-in|unlock|door|alarm|recovery|activation|pairing|2fa)\s?codes?'
           r'|(?:api|secret|private|access|licen[cs]e|encryption|network|wifi|wi-fi|wpa2?)\s?keys?'
           r'|(?:access|api|auth|bearer)\s?tokens?|secrets?|credentials?'
           r'|(?:zugangs|tür|sicherheits|bestätigungs|freischalt|verifizierungs|anmelde|wlan)-?(?:codes?|schlüssel|passwor(?:t|te))'
           r'|contrase(?:ñ|n)a|mot de passe|passwort|kennwort|密码|密碼|パスワード|mật khẩu|kata sandi)')
_THAI_SECRET = r'(?:รหัสผ่าน|พาสเวิร์ด|พาสเวิด|พาสเวิร์ค|พาส|รหัสเข้า(?:ใช้งาน|ระบบ)?|รหัส(?:\s?(?:wifi|ไวไฟ|otp|pin))?)'
_LABEL = rf'(?:(?<![A-Za-z]){_SECRET}(?![A-Za-z])|{_THAI_SECRET})'
# Words after "password is" that say something about it instead of giving it.
_NOT_A_VALUE = (r'(?:not|no|wrong|incorrect|invalid|expired|expiring|required|needed|missing|working|still|being|the\ssame'
                r'|unknown|correct|lost|forgotten|protected|fine|ok|okay|in|on|for|available|attached|different|now\snot|broken|locked|blocked|gone|reset'
                r'|nicht|kein|keine|falsch|ungültig|abgelaufen|unbekannt|gesperrt|weg|korrekt|richtig|noch|leider|wieder|dasselbe|vergessen|erforderlich|nötig|im|auf|bei'
                r'|ไม่|ผิด|หมดอายุ|please|bitte|help)(?![\w])')
# Says who may come in, but is an everyday word too: only what follows a colon counts.
_LOGIN = (r'(?<![A-Za-z])(?:log-?ins?|log-?in\s(?:data|details|daten)|zugangsdaten|anmeldedaten|zugang|benutzer(?:name|konto)?\s?(?:und|/|\+|&)\s?passwort'
          r'|user(?:name)?\s?(?:and|/|\+|&)\s?pass(?:word)?|ข้อมูลเข้าระบบ)(?![A-Za-z])')
_PASSWORD = r'(?<![A-Za-z])(?:pass\s?words?|pass\s?codes?|passwd|pwd|pw|passwort|kennwort)(?![A-Za-z])'
# Words after "password" without anything in between that are not the password.
_PLAIN_WORD = (r'(?:for|is|are|was|were|will|would|has|have|had|can|could|may|must|should|does|did|do|to|of|on|in|at|by|from|with|without|and|or|but|as|if|so|then|than'
               r'|that|this|the|a|an|your|our|my|their|his|her|its|we|you|it|they|i|he|she|not|no|now|again|also|only|please|pls|thanks|thank|reset|change|changed|changes'
               r'|update|updated|expired|expires|expiry|works?|worked|working|needs?|needed|problems?|issues?|errors?|requests?|required|protected|protection|manager'
               r'|recovery|policy|field|box|screen|page|link|less|via|when|because|since|after|before|until|which|where|who|how|sent|here|there|too|yet|still|already'
               r'|für|ist|sind|war|wurde|wird|hat|habe|haben|funktioniert|geht|geändert|ändern|änderung|eingabe|schutz|feld|liste|zurücksetzen|vergessen|und|oder|aber|auf|zu|zum|zur|von|vom|mit|ohne|bei'
               r'|nicht|noch|bitte|danke|nochmal|neu|der|die|das|dem|den|lautet|lauten|heißt|heisst|wieder|nach|im|am|an|per|schicken|senden)(?!\w)')
_CODE = r'(?=[^\s,;]{0,60}[\d!@#$%^&*_+=~?])[^\s,;]{3,}'  # one word with a digit or a sign in it

_RULES = [re.compile(pattern, re.IGNORECASE | flags) for pattern, flags in (
    # -----BEGIN ... PRIVATE KEY----- to its end, or to the end of the text when that is missing
    (r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)', re.DOTALL),
    # name:password@host in a link
    (r'(?<=://)[^\s/@:]{1,100}:[^\s/@]{1,200}(?=@)', 0),
    # the value of a telling parameter in a link
    (r'(?<=[?&#])(?:[a-z_-]{0,40}(?:token|key|secret|password|passwd|pwd|code|sig|signature|auth|session)[a-z_-]{0,40})=[^\s&#]+', 0),
    # "Password: ...", also with a few words in between and with the value on the next line
    (rf'(?P<keep>{_LABEL}[^\n:=|.]{{0,40}}?[)"”’\']?\s*(?:[:=|：]|คือ|\s[-–—]+\s)[ \t]*+\n?+[ \t]*+)(?!{_NOT_A_VALUE})[^\n]+', 0),
    # "Login: admin / hotel123"
    (rf'(?P<keep>{_LOGIN}[^\n:=|.]{{0,40}}?\s*[:=|：][ \t]*+\n?+[ \t]*+)(?!{_NOT_A_VALUE})[^\n]+', 0),
    # "user hotel pass bluewhale"
    (rf'(?P<keep>\b(?:user(?:name)?|benutzer(?:name)?|log-?in)\b\s*[:=]?\s*)(?!{_PLAIN_WORD})\S+\s*[,;/]?\s*(?:und |and )?\b(?:pass(?:word|wort|code)?|pwd?|kennwort)\b\s*[:=]?\s*(?!{_PLAIN_WORD})\S+', 0),
    # "the password for the player is ..."
    (rf'(?P<keep>{_LABEL}[^\n:=|.]{{0,40}}?\s(?:is|are|was|will be|would be|has been changed to|remains|wäre|ist|sind|lautet|lauten|hei(?:ß|ss)t|wurde geändert (?:auf|zu|in))(?:\s(?:now|jetzt|nun))?\s+)'
     rf'(?!{_NOT_A_VALUE})[^\n]+?(?=[.!?](?:\s|\Z)|\n|\Z)', 0),
    # "the password will change to bluewhale", "der Code lautet 4711", "Pass ist blauwal"
    (rf'(?P<keep>{_LABEL}[^\n:=|.]{{0,30}}?\s(?:change[sd]?|geändert|ändert\ssich)\s(?:to|auf|in|zu)\s+)[^\s,;]{{2,}}', 0),
    (rf'(?P<keep>\bcodes?\s?(?:[:=]|\s(?:is|are|ist|lautet|lauten))\s*)(?=[^\s,;]{{0,60}}\d){_CODE}', 0),
    (rf'(?P<keep>\bpass\s(?:ist|lautet)\s+)(?!{_NOT_A_VALUE})[^\s,;]{{3,}}', 0),
    # "changed the password to X42", "password X42", "password "X""
    (rf'(?P<keep>{_LABEL}\s+(?:to|as|with|now)?\s*){_CODE}', 0),
    (rf'(?P<keep>{_LABEL}\s*(?:to|as)?\s*)["“‘\'][^"”’\'\n]{{2,80}}["”’\']', 0),
    # "password bluewhale", and in Thai also without a space
    (rf'(?P<keep>{_PASSWORD}(?:[ \t]+(?:neu|new)[ \t]+|[ \t]+|[-–/]))(?!{_PLAIN_WORD})\w[^\s,;]{{2,}}', 0),
    # "password" alone on a line, one word on the next
    (rf'(?P<keep>^[^\w\n]{{0,3}}(?:\w{{1,12}} ){{0,2}}{_PASSWORD}[ \t]*\n+)(?!{_PLAIN_WORD})[^\s,;]{{3,}}(?=[ \t]*(?:\n|\Z))', re.MULTILINE),
    (rf'(?P<keep>{_THAI_SECRET}[ \t]*(?:คือ|ใหม่|เป็น)?[ \t]*)[A-Za-z0-9!-/:-@]{{3,}}', 0),
    # "the wifi is bluewhale99"
    (rf'(?P<keep>(?:\bwi-?fi\b|\bwlan\b|ไวไฟ)[^\n.]{{0,30}}?(?:\bis\b|\bist\b|\blautet\b|[:=]|คือ)\s*){_CODE}', 0),
    # the number on the back of a card
    (r'(?P<keep>\b(?:cvv2?|cvc2?|card (?:security|verification) (?:code|value|number)|kartenprüfnummer|prüfziffer)\b[^\n\d]{0,12})\d{3,4}\b', 0),
    # "X42 is the password"
    (r'(?P<keep>\bpass\s*[:=]\s*)\S+', 0),
    (rf'\S{{1,100}}(?P<tail>\s+(?:is|=)\s+(?:(?:the|your|our|my|its|a)\s+)?(?:new\s+|temporary\s+|current\s+)?{_LABEL})', 0),
    # bank accounts, identity papers
    (r'(?P<keep>(?:\baccounts?(?:\s?(?:no|nos|num|number|numbers|nr))?|\ba/c(?:\s?no)?|\bacct|\bpassport|\bnational\sid|\bid\scard'
     r'|\btax\sid|\btin|\bkonto(?:nummer|nr)?|\bbankverbindung|\breisepass(?:nummer|nr)?|\b(?:personal)?ausweis(?:nummer|nr)?|\bsteuer(?:nummer|-?id)'
     r'|เลขที่บัญชี|บัญชีเลขที่|เลขบัญชี|เลขบัตรเครดิต|เลขบัตรประชาชน|หนังสือเดินทาง)'
     r'[^\n\d]{0,30}?)(?=[A-Z]{0,3}\d)[A-Z]{0,3}\d[\d \-]{4,}\d', 0),
    (r'(?P<keep>บัตร[^\n\d]{0,20})\d[\d \-]{2,}\d', 0),
    # keys and tokens by their shape
    (r'\beyJ[\w-]{8,1000}(?:\.[\w-]+){1,2}', 0),
    (r'\b(?:sk|pk|rk|ghp|gho|ghs|github_pat|glpat|xox[abprs]|AKIA|ASIA|AIza|ya29)[-_.A-Za-z0-9]{12,}', 0),
)]
_IBAN = re.compile(r'\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b', re.IGNORECASE | re.ASCII)
_ON_A_CARD = re.compile(r'\b(?:cards?|visa|master\s?card|amex|cvv2?|cvc2?|kreditkarten?|karte)\b|บัตรเครดิต', re.IGNORECASE)
_EXPIRY = re.compile(r'(\b(?:exp(?:iry|ires|iration)?(?:\sdate)?|valid (?:thru|until|to)|gültig bis|หมดอายุ)\b[^\n\d]{0,8})\d{1,2}\s?[/-]\s?\d{2,4}\b', re.IGNORECASE)
_DIGITS = re.compile(r'(?<![\d+])\d(?:[ -]?\d){12,18}(?!\d)')
_LONG_WORD = re.compile(r'(?<![\w@./-])(?=[\w-]*[a-z])(?=[\w-]*[A-Z])(?=[\w-]*\d)[A-Za-z0-9_-]{24,}(?![\w@-])')
_HEX = re.compile(r'\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{32,}\b', re.IGNORECASE)
_REMOTE = re.compile(r'team\s?viewer|any\s?desk|rust\s?desk|splashtop|ultra\s?viewer|chrome\sremote|remote\s(?:desktop|access|support|id)'
                     r'|\bvnc\b|\brdp\b|\bssh\b', re.IGNORECASE)
_REMOTE_REACH = 240  # characters after the name in which its numbers and codes stand
_REMOTE_CODE = re.compile(r'\b\d(?:[ -]?\d){5,}\b|\b(?=\w*\d)(?=\w*[A-Za-z])\w{5,}\b|(?<=\bid)\W{1,3}\d[\d ]{3,}', re.IGNORECASE)


def _luhn(digits):
    total = 0
    for place, char in enumerate(reversed(digits)):
        value = int(char) * (2 if place % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _iban(found):
    """In small letters it can be ordinary words, so there the check digits have to be right."""
    text = found[0]
    if text.upper() != text:
        # Words that follow it may have been taken along, so every shorter reading is tried as well.
        parts = text.split(' ')
        for length in range(len(parts), 0, -1):
            number = ''.join(parts[:length]).upper()
            if len(number) >= 15 and int(''.join(str(int(char, 36)) for char in number[4:] + number[:4])) % 97 == 1:
                return ' '.join([REMOVED, *parts[length:]])
        return text
    return REMOVED


def _keep_label(found):
    groups = found.groupdict()
    return f"{groups.get('keep') or ''}{REMOVED}{groups.get('tail') or ''}"


def _remote_codes(text):
    out, at = [], 0
    for found in _REMOTE.finditer(text):
        if found.end() < at:
            start = at
        else:
            out.append(text[at:found.end()])
            start = found.end()
        end = max(start, min(len(text), found.end() + _REMOTE_REACH))
        while end < len(text) and not text[end].isspace():  # never cut a code in two
            end += 1
        out.append(_REMOTE_CODE.sub(REMOVED, text[start:end]))
        at = end
    return ''.join(out) + text[at:]


def tidy(text):
    """The text with every run of blanks as one and never more than one empty line."""
    return re.sub(r'\n(?: ?\n){2,}', '\n\n', re.sub(r'[^\S\n]{2,}', ' ', text))


def visible(text):
    """The text without characters that cannot be seen, which can hide or split words, and without long gaps."""
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
    if not has_control(text, allow_newlines=True):
        return tidy(text)
    kept = []
    for char in text:
        if char in REFUSED_FORMAT_CHARACTERS or 0xE0000 <= ord(char) <= 0xE007F:
            continue
        kept.append(' ' if has_control(char, allow_newlines=True, allow_format=True) else char)
    return tidy(''.join(kept))


_NAMES_A_SECRET = re.compile(rf'{_LABEL}|{_LOGIN}', re.IGNORECASE)
_LOOKS_LIKE_ONE = re.compile(r'(?<!\S)(?=\S{0,60}\d)[^\s,;]{4,60}(?!\S)|^[^\w\n]{0,3}[^\s,;]{3,60}$', re.MULTILINE)


def blank_under(subject, body):
    """``body`` without what may be the secret that ``subject`` announces: "Security code for the player"
    with nothing but the code below it. Words with a digit go, and lines of one word."""
    return _LOOKS_LIKE_ONE.sub(REMOVED, tidy(body)) if _NAMES_A_SECRET.search(tidy(subject)) else body


def blank(text):
    """``text`` with every recognised secret replaced by ``[removed]``."""
    text = tidy(text)
    for rule in _RULES:
        text = rule.sub(_keep_label, text)
    text = _remote_codes(text)
    text = _IBAN.sub(_iban, text)
    if _ON_A_CARD.search(text):
        text = _EXPIRY.sub(rf'\1{REMOVED}', text)
    text = _DIGITS.sub(lambda found: REMOVED if _luhn(re.sub(r'\D', '', found[0])) else found[0], text)
    return _HEX.sub(REMOVED, _LONG_WORD.sub(REMOVED, text))
