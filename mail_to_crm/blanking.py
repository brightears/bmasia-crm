"""Takes passwords, access codes, card and account numbers and keys out of a text.

Runs before the model sees a mail and before anything from it is stored, so what is taken out
is in no prompt, activity, change or case. When in doubt it takes out too much: a finding that
rests on a removed passage is dropped later. It works on patterns, so a secret written in an
unusual way ("the usual word plus 22") can stay.
"""
import re

from agent_inbox.validation import REFUSED_FORMAT_CHARACTERS, has_control

REMOVED = '[removed]'

_SECRET = (r'(?:pass\s?words?|pass\s?codes?|pass\s?phrases?|passwd|pwd|p/w|pw|pin(?:\s?codes?|\s?numbers?)?|otp'
           r'|one[- ]time\s(?:codes?|passwords?|pins?)'
           r'|(?:verification|security|access|login|log-in|unlock|door|alarm|recovery|activation|pairing|2fa)\s?codes?'
           r'|(?:api|secret|private|access|licen[cs]e|encryption|network|wifi|wi-fi|wpa2?)\s?keys?'
           r'|(?:access|api|auth|bearer)\s?tokens?|secrets?|credentials?'
           r'|contrase(?:ñ|n)a|mot de passe|passwort|kennwort|密码|密碼|パスワード|mật khẩu|kata sandi)')
_THAI_SECRET = r'(?:รหัสผ่าน|พาสเวิร์ด|พาสเวิด|รหัสเข้า(?:ใช้งาน|ระบบ)?|รหัส(?:\s?(?:wifi|ไวไฟ|otp|pin))?)'
_LABEL = rf'(?:(?<![A-Za-z]){_SECRET}(?![A-Za-z])|{_THAI_SECRET})'
# Words after "password is" that say something about it instead of giving it.
_NOT_A_VALUE = (r'(?:not|no|wrong|incorrect|invalid|expired|expiring|required|needed|missing|working|still|being|the\ssame'
                r'|unknown|correct|lost|forgotten|protected|fine|ok|okay|in|on|for|available|attached|different|now\snot|broken|locked|blocked|gone|reset'
                r'|ไม่|ผิด|หมดอายุ)(?![\w])')
_CODE = r'(?=[^\s,;]*[\d!@#$%^&*_+=~?])[^\s,;]{3,}'  # one word with a digit or a sign in it

_RULES = [re.compile(pattern, re.IGNORECASE | flags) for pattern, flags in (
    # -----BEGIN ... PRIVATE KEY----- to its end, or to the end of the text when that is missing
    (r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)', re.DOTALL),
    # name:password@host in a link
    (r'(?<=://)[^\s/@:]+:[^\s/@]+(?=@)', 0),
    # the value of a telling parameter in a link
    (r'(?<=[?&#])(?:[a-z_-]*(?:token|key|secret|password|passwd|pwd|code|sig|signature|auth|session)[a-z_-]*)=[^\s&#]+', 0),
    # "Password: ...", also with a few words in between and with the value on the next line
    (rf'(?P<keep>{_LABEL}[^\n:=|.]{{0,40}}?[)"”’\']?\s*(?:[:=|：]|คือ|\s[-–—]+\s)[ \t]*\n?[ \t]*)(?!{_NOT_A_VALUE})[^\n]+', 0),
    # "the password for the player is ..."
    (rf'(?P<keep>{_LABEL}[^\n:=|.]{{0,40}}?\s(?:is|are|was|will be|would be|has been changed to|remains)(?:\snow)?\s+)'
     rf'(?!{_NOT_A_VALUE})[^\n]+?(?=[.!?](?:\s|\Z)|\n|\Z)', 0),
    # "changed the password to X42", "password X42", "password "X""
    (rf'(?P<keep>{_LABEL}\s+(?:to|as|with|now)?\s*){_CODE}', 0),
    (rf'(?P<keep>{_LABEL}\s*(?:to|as)?\s*)["“‘\'][^"”’\'\n]{{2,80}}["”’\']', 0),
    # "X42 is the password"
    (r'(?P<keep>\bpass\s*[:=]\s*)\S+', 0),
    (rf'\S+(?P<tail>\s+(?:is|=)\s+(?:(?:the|your|our|my|its|a)\s+)?(?:new\s+|temporary\s+|current\s+)?{_LABEL})', 0),
    # bank accounts, identity papers
    (r'(?P<keep>(?:\baccounts?(?:\s?(?:no|nos|num|number|numbers|nr))?|\ba/c(?:\s?no)?|\bacct|\bpassport|\bnational\sid|\bid\scard'
     r'|\btax\sid|เลขที่บัญชี|บัญชีเลขที่|เลขบัญชี|เลขบัตรประชาชน|หนังสือเดินทาง)'
     r'[^\n\d]{0,30}?)(?=[A-Z]{0,3}\d)[A-Z]{0,3}\d[\d \-]{4,}\d', 0),
    # keys and tokens by their shape
    (r'\beyJ[\w-]{8,}(?:\.[\w-]+){1,2}', 0),
    (r'\b(?:sk|pk|rk|ghp|gho|ghs|github_pat|glpat|xox[abprs]|AKIA|ASIA|AIza|ya29)[-_.A-Za-z0-9]{12,}', 0),
)]
_IBAN = re.compile(r'\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b')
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


def visible(text):
    """The text without characters that cannot be seen, which can hide or split words."""
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
    if not has_control(text, allow_newlines=True):
        return text
    kept = []
    for char in text:
        if char in REFUSED_FORMAT_CHARACTERS or 0xE0000 <= ord(char) <= 0xE007F:
            continue
        kept.append(' ' if has_control(char, allow_newlines=True, allow_format=True) else char)
    return ''.join(kept)


def blank(text):
    """``text`` with every recognised secret replaced by ``[removed]``."""
    for rule in _RULES:
        text = rule.sub(_keep_label, text)
    text = _remote_codes(text)
    text = _IBAN.sub(REMOVED, text)
    text = _DIGITS.sub(lambda found: REMOVED if _luhn(re.sub(r'\D', '', found[0])) else found[0], text)
    return _HEX.sub(REMOVED, _LONG_WORD.sub(REMOVED, text))
