"""Header parsing for captured mail. Pure functions: no database, no network.

Input is a message in Gmail API shape (``users.messages.get`` with
``format=metadata`` or ``format=full``). Header values may arrive folded and
with RFC 2047 encoded words still in place; both are handled.

Hostile input is bounded before it is parsed, so one message costs at most
milliseconds and a few MB however it is built:

* every header value is cut to ``MAX_HEADER`` (Subject to ``MAX_SUBJECT_RAW``)
  before unfolding or decoding;
* at most ``MAX_ENCODED_WORDS`` encoded words are decoded per header;
* address lists are split by a linear scanner and cut at ``MAX_ADDRESSES``;
* References keeps the first id and the last ``MAX_REFERENCES_TAIL``;
* MIME is walked iteratively, at most ``MAX_MIME_DEPTH`` deep and
  ``MAX_MIME_PARTS`` parts, each text part cut to ``MAX_PART_BYTES``;
* HTML is turned into text by a linear scanner, not by regular expressions.

Every stored string is cleaned for the database (NUL removed, lone surrogates
replaced) and cut to its column limit. Anything cut or bounded is recorded in
``ParsedMessage.flags`` ('truncated', 'bounded'). Nothing here raises on bad
input: what cannot be parsed is recorded in ``ParsedMessage.defects``.
"""
import base64
import binascii
import email.header
import email.utils
import hashlib
import html
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone as dt_timezone

from .visible_html import MAX_TAG, Hidden, attributes_of


# Column limits (see models.py).
MAX_SUBJECT = 300
MAX_NAME = 200
MAX_ADDRESS = 320
MAX_DOMAIN = 253
MAX_MESSAGE_ID = 500          # column is 512; longer ids are hashed
MAX_GMAIL_ID = 64
MAX_LABELS = 100
MAX_FILENAME = 255
MAX_BODY_CHARS = 64 * 1024

# Input bounds, applied before any parsing.
MAX_HEADER = 16 * 1024
MAX_SUBJECT_RAW = 2 * 1024
MAX_HEADER_ENTRIES = 500
MAX_ENCODED_WORDS = 100
MAX_ADDRESSES = 100
MAX_ADDRESS_PIECE = 1024
MAX_REFERENCES_TAIL = 20
MAX_MIME_DEPTH = 20
MAX_MIME_PARTS = 200
MAX_PART_BYTES = 512 * 1024
MAX_ATTACHMENTS = 50

# A claimed Date further than this from Gmail's internal date is flagged.
DATE_MISMATCH = timedelta(days=2)

# Headers the sync engine asks Gmail for with format=metadata.
# X-BMAsia-Email-ID is set by crm_app.services.email_service on mail the CRM sends.
METADATA_HEADERS = (
    'From', 'To', 'Cc', 'Reply-To', 'Subject', 'Date', 'Message-ID', 'In-Reply-To',
    'References', 'List-Id', 'Auto-Submitted', 'Precedence', 'X-BMAsia-Email-ID',
    'Authentication-Results',
)

FLAG_TRUNCATED = 'truncated'      # a value was cut to its column limit
FLAG_BOUNDED = 'bounded'          # an input bound was hit; only part was read
FLAG_DATE_MISMATCH = 'date_mismatch'
FLAG_SYNTHETIC_ID = 'synthetic_id'
FLAG_PLACEHOLDER_ID = 'placeholder_message_id'   # <>, <none> and the like: treated as missing
FLAG_NO_INTERNAL_DATE = 'no_internal_date'       # Gmail gave no usable date: capture time used
# About the body. A reader of the stored text cannot take it for what the sender visibly wrote.
FLAG_BODY_UNCLEAR = 'body_unclear'               # styling that cannot be judged, or two versions that differ
FLAG_BODY_LEFT_OUT = 'body_left_out'             # much of the mail is not in the stored text
FLAG_BODY_QUOTED_FIRST = 'body_quoted_first'     # it starts with an older mail; nothing stands above that
BODY_FLAGS = frozenset({FLAG_BODY_UNCLEAR, FLAG_BODY_LEFT_OUT, FLAG_BODY_QUOTED_FIRST})

_FOLD_RE = re.compile(r'\r?\n[ \t]*')
_ANGLE_ID_RE = re.compile(r'<([^<>\s]+)>')
_ENCODED_WORD_RE = re.compile(r'=\?[^?\s]{1,40}\?[bBqQ]\?[^?\s]{0,2000}\?=')
_SURROGATE_RE = re.compile('[\ud800-\udfff]')
_REPLY_PREFIX_RE = re.compile(
    r'^\s*(?:(?:re|aw|sv|vs|antw|fw|fwd|wg|tr|rv|ตอบกลับ|ส่งต่อ)\s*(?:\[\d+\])?\s*[:：]\s*'
    r'|\[(?:ext|external)\]\s*)',
    re.IGNORECASE,
)
_WS_RE = re.compile(r'\s+')
_QUOTE_INTRO_RE = re.compile(
    r'^(?:On .{0,200} wrote:|_{10,}|From: .{1,500}'
    r'|-{2,}\s*(?:Original Message|Ursprüngliche Nachricht|Originalnachricht|Message d.origine|Mensaje original'
    r'|ข้อความต้นฉบับ)\s*-{2,})$',
    re.IGNORECASE,
)
# "On <date> <name> wrote:" in the languages our customers write in. Mail programs wrap it, so up to
# three lines are read as one; it always names a date or an address, which has a digit or an @.
_WROTE_RE = re.compile(
    r'^(?=.*[\d@])(?:On .{0,400} wrote|Am .{0,400}schrieb.{0,300}|เมื่อ.{0,400}เขียนว่า|ใน.{0,400}เขียนว่า|Le .{0,400} a écrit'
    r'|El .{0,400} escribió|Il .{0,400} ha scritto|Op .{0,400} schreef.{0,300}|Em .{0,400} escreveu)\s*[:：]$',
    re.IGNORECASE,
)
# Outlook puts no line above the older mail, only its header: a sender, then a date, a recipient or a subject.
_HEADER_FROM_RE = re.compile(r'^\W{0,3}(?:From|Von|จาก|De|Da|Van)\s*[:：]', re.IGNORECASE)
_HEADER_NEXT_RE = re.compile(
    r'^\W{0,3}(?:Sent|Date|To|Subject|Gesendet|Datum|An|Betreff|ส่ง|ส่งเมื่อ|วันที่|ถึง|เรื่อง|Envoyé|À|Objet|Enviado|Para|Asunto'
    r'|Inviato|A|Oggetto|Verzonden|Aan|Onderwerp)\s*[:：]', re.IGNORECASE)


class Flags(set):
    """The flags and defects collected while parsing one message."""


# --- cleaning and bounds ---------------------------------------------------

def clean(value, limit=None, flags=None):
    """A string the database accepts: NUL removed, lone surrogates replaced,
    cut to ``limit`` (recorded as 'truncated' in ``flags``)."""
    if value is None:
        return ''
    value = str(value)
    if '\x00' in value:
        value = value.replace('\x00', '')
    value = _SURROGATE_RE.sub('�', value)
    if limit is not None and len(value) > limit:
        value = value[:limit]
        if flags is not None:
            flags.add(FLAG_TRUNCATED)
    return value


def bound(value, limit, flags=None):
    """Cut raw input before parsing it (recorded as 'bounded')."""
    value = '' if value is None else str(value)
    if len(value) > limit:
        if flags is not None:
            flags.add(FLAG_BOUNDED)
        return value[:limit]
    return value


def clip(value, limit):
    value = value or ''
    return value if len(value) <= limit else value[:limit]


def unfold(value, limit=MAX_HEADER, flags=None):
    """Join folded header lines (CRLF or LF followed by whitespace)."""
    value = bound(value, limit, flags)
    if not value:
        return ''
    return _FOLD_RE.sub(' ', value).replace('\r', '').replace('\n', ' ').strip()


def decode_words(value, flags=None, limit=MAX_HEADER):
    """Decode RFC 2047 encoded words; never raises. At most
    ``MAX_ENCODED_WORDS`` words are decoded; unknown charsets degrade to
    replacement characters rather than losing the text."""
    value = unfold(value, limit, flags)
    if not value or '=?' not in value:
        return clean(value)
    count, cut = 0, None
    for match in _ENCODED_WORD_RE.finditer(value):
        count += 1
        if count == MAX_ENCODED_WORDS:
            cut = match.end()
            break
    if count == 0:
        return clean(value)
    if cut is not None and cut < len(value):
        value = value[:cut]
        if flags is not None:
            flags.add(FLAG_BOUNDED)
    try:
        parts = email.header.decode_header(value)
    except Exception:
        return clean(value)
    try:
        text = str(email.header.make_header(parts))
    except Exception:
        pieces = []
        for chunk, charset in parts:
            if isinstance(chunk, str):
                pieces.append(chunk)
                continue
            decoded = None
            for candidate in (charset, 'utf-8'):
                if not candidate:
                    continue
                try:
                    decoded = chunk.decode(candidate, errors='replace')
                    break
                except (LookupError, TypeError):
                    continue
            pieces.append(decoded if decoded is not None else chunk.decode('latin-1', 'replace'))
        text = ''.join(pieces)
    return clean(_WS_RE.sub(' ', text).strip())


# --- addresses -------------------------------------------------------------

@dataclass(frozen=True)
class Address:
    address: str          # lower-case, as written (plus tag kept); never the display name
    display_name: str
    domain: str           # lower-case ASCII (IDN as punycode); '' when there is none
    valid: bool           # False when the address could not be parsed cleanly

    @property
    def match_key(self):
        return match_key(self.address)


def _ascii_domain(domain):
    if not domain or domain.isascii():
        return domain
    try:
        return domain.encode('idna').decode('ascii')
    except (UnicodeError, ValueError):
        return domain


def normalise_address(value, flags=None):
    """Lower-case, trim, drop angle brackets, 'mailto:' and a trailing dot;
    the domain as ASCII; cut to the column limits."""
    value = clean(value).strip().strip('<>').strip().rstrip('.').lower()
    if value.startswith('mailto:'):
        value = value[7:]
    if '@' in value:
        local, domain = value.rsplit('@', 1)
        domain = clean(_ascii_domain(domain.strip().rstrip('.')), MAX_DOMAIN, flags)
        value = f'{local}@{domain}'
    return clean(value, MAX_ADDRESS, flags)


def address_domain(address):
    if '@' not in address:
        return ''
    return clip(address.rsplit('@', 1)[1].strip().rstrip('.').lower(), MAX_DOMAIN)


def match_key(address):
    """Key used to compare addresses: lower-case, plus-addressing removed.

    ``Name+tag@Example.com`` and ``name@example.com`` give the same key.
    """
    address = normalise_address(address)
    if '@' not in address:
        return address
    local, domain = address.rsplit('@', 1)
    local = local.split('+', 1)[0] if '+' in local and not local.startswith('+') else local
    return f'{local}@{domain}'


def _make_address(addr, name, flags=None):
    address = normalise_address(addr, flags)
    name = clean(decode_words(name or '', flags).strip().strip('"').replace('\\"', '"').strip(),
                 MAX_NAME, flags)
    domain = address_domain(address)
    local = address.rsplit('@', 1)[0] if '@' in address else ''
    quoted_local = len(local) >= 2 and local.startswith('"') and local.endswith('"')
    valid = (bool(local) and bool(domain) and '.' in domain and ' ' not in domain
             and (quoted_local or ('@' not in local and ' ' not in local and '"' not in local)))
    return Address(address=address, display_name=name, domain=domain, valid=valid)


def _split_address_list(raw, flags=None):
    """Split on ',' and ';' outside quotes, comments and angle brackets; drop
    group names ('Team:'). Linear in the input; at most ``MAX_ADDRESSES``."""
    pieces, buf = [], []
    quote = esc = False
    angle = paren = 0
    for ch in raw:
        if esc:
            buf.append(ch)
            esc = False
            continue
        if quote:
            if ch == '\\':
                esc = True
            elif ch == '"':
                quote = False
            buf.append(ch)
            continue
        if ch == '"':
            quote = True
        elif ch == '(':
            paren += 1
        elif ch == ')' and paren:
            paren -= 1
        elif ch == '<' and not paren:
            angle += 1
        elif ch == '>' and angle and not paren:
            angle -= 1
        elif not paren and not angle and ch in ',;':
            piece = ''.join(buf).strip()
            if piece:
                pieces.append(piece)
                if len(pieces) >= MAX_ADDRESSES:
                    if flags is not None:
                        flags.add(FLAG_BOUNDED)
                    return pieces
            buf = []
            continue
        elif not paren and not angle and ch == ':':
            buf = []          # a group name ends here
            continue
        buf.append(ch)
    piece = ''.join(buf).strip()
    if piece:
        pieces.append(piece)
    return pieces


_ANGLE_RE = re.compile(r'<([^<>]*)>')
_COMMENT_RE = re.compile(r'\([^()]*\)')
_QUOTED_LOCAL_RE = re.compile(r'"(?:[^"\\\r\n]|\\.){1,64}"@[^\s<>,;()"]{1,253}')


def _piece_to_address(piece, flags=None):
    piece = bound(piece.strip(), MAX_ADDRESS_PIECE, flags)
    if not piece:
        return None
    angles = _ANGLE_RE.findall(piece)
    with_at = [a for a in angles if '@' in a]
    if angles:
        # The angle address is the address, whatever the display name says:
        # 'evil@x.test <real@y.test>' is from real@y.test.
        addr = (with_at or angles)[-1]
        name = piece[:piece.find('<')]
    else:
        quoted = _QUOTED_LOCAL_RE.search(piece)
        if quoted:
            # "john doe"@x.test: a quoted local part may hold spaces.
            addr, name = quoted.group(0), ''
        else:
            text = _COMMENT_RE.sub(' ', piece)
            tokens = [t for t in text.split() if '@' in t]
            addr = tokens[-1] if tokens else text.strip()
            name = ''
    if not addr.strip() and not name.strip():
        return None
    return _make_address(addr, name, flags)


_LOOSE_ADDRESS_RE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9.-]{1,253}")
MAX_OVERFLOW = 2000


def scan_addresses(value, limit=MAX_OVERFLOW):
    """Every address-looking token in a header, linear and bounded by the
    header cap: used when the address list was cut, so a customer listed after
    the first ``MAX_ADDRESSES`` recipients can still be recognised."""
    raw = unfold(value, MAX_HEADER)
    out, seen = [], set()
    for match in _LOOSE_ADDRESS_RE.finditer(raw):
        item = _make_address(match.group(0), '')
        if item.address and item.address not in seen:
            seen.add(item.address)
            out.append(item)
            if len(out) >= limit:
                break
    return out


def parse_address_list(value, flags=None):
    """Parse a From/To/Cc/Reply-To value into ``Address`` objects.

    Handles folding, encoded-word display names, group syntax (members are
    returned, the group name is dropped), duplicates (first one wins) and
    malformed input (returned with ``valid=False`` rather than dropped).
    Linear in the input and bounded; never raises.
    """
    raw = unfold(value, MAX_HEADER, flags)
    if not raw:
        return []
    out, seen = [], set()
    for piece in _split_address_list(raw, flags):
        try:
            item = _piece_to_address(piece, flags)
        except Exception:
            item = None
        if item is None or not item.address or item.address in seen:
            continue
        seen.add(item.address)
        out.append(item)
    return out


# --- message ids and conversations -----------------------------------------

def _hash_id(prefix, raw):
    return f'{prefix}:' + hashlib.sha256(raw.encode('utf-8', 'replace')).hexdigest()


def normalise_message_id(value):
    """The canonical form of an RFC 5322 Message-ID (see ``identity.py``).

    1. Unfold and take the first ``<...>`` token without whitespace inside;
       remove the angle brackets and surrounding whitespace; keep the case.
    2. A value without such a token but without whitespace is used as is
       (angle brackets stripped).
    3. Anything else that is not empty (``<a b@x.test>``) becomes
       ``raw:<sha256 of the unfolded value>``, so different malformed ids never
       collide.
    4. An id longer than ``MAX_MESSAGE_ID`` becomes ``long:<sha256>``.
    NUL and lone surrogates are removed first. Returns '' when there is none.
    """
    raw = clean(unfold(value, 4096)).strip()
    if not raw:
        return ''
    found = _ANGLE_ID_RE.search(raw)
    if found:
        token = found.group(1).strip()
    elif not any(c.isspace() for c in raw):
        token = raw.strip('<>').strip()
    else:
        return _hash_id('raw', raw)
    if not token:
        return _hash_id('raw', raw)
    if len(token) > MAX_MESSAGE_ID:
        return _hash_id('long', token)
    return token


# Values some software writes when it has no real Message-ID. Two different
# messages with one of these must not share a key, so they count as missing.
PLACEHOLDER_MESSAGE_IDS = frozenset({
    '', '@', 'none', 'null', 'nil', 'na', 'n/a', 'unknown', 'undefined', 'missing', '0', '-',
    'localhost', '@localhost', 'message-id', 'messageid', 'msgid', 'no-id', 'noid', 'id', 'x',
})


def is_placeholder_message_id(value):
    """True for an empty or well-known junk Message-ID such as ``<>`` or
    ``<none>`` (case-insensitive, angle brackets and spaces ignored)."""
    raw = clean(unfold(value, 512)).strip()
    if not raw:
        return False
    core = raw.strip('<> \t').strip().lower()
    return core in PLACEHOLDER_MESSAGE_IDS or not any(c.isalnum() for c in core)


def parse_id_list(value, flags=None):
    """Message-ids from References or In-Reply-To, in order, de-duplicated;
    the first id and the last ``MAX_REFERENCES_TAIL`` are kept. An over-long
    header is read from its first KB and its last part, where the root and
    the most recent parents are."""
    value = '' if value is None else str(value)
    if len(value) > MAX_HEADER:
        value = value[:1024] + ' ' + value[-(MAX_HEADER - 1024):]
        if flags is not None:
            flags.add(FLAG_BOUNDED)
    raw = unfold(value, MAX_HEADER + 1, flags)
    if not raw:
        return []
    ids = _ANGLE_ID_RE.findall(raw)
    if not ids:
        ids = [t.strip('<>') for t in raw.split() if '@' in t]
    out, seen = [], set()
    for item in ids:
        item = normalise_message_id(f'<{item}>')
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    if len(out) > MAX_REFERENCES_TAIL + 1:
        out = out[:1] + out[-MAX_REFERENCES_TAIL:]
        if flags is not None:
            flags.add(FLAG_BOUNDED)
    return out


def conversation_key(message_id, in_reply_to, references):
    """First id in References, else In-Reply-To, else the message's own id."""
    if references:
        return references[0]
    if in_reply_to:
        return in_reply_to
    return message_id


def normalise_subject(subject, flags=None):
    """Subject without reply/forward prefixes, lower-case, whitespace collapsed."""
    text = decode_words(subject or '', flags, MAX_SUBJECT_RAW)
    for _ in range(20):
        new = _REPLY_PREFIX_RE.sub('', text, count=1)
        if new == text:
            break
        text = new
    return clean(_WS_RE.sub(' ', text).strip().lower(), MAX_SUBJECT)


def is_reply_subject(subject):
    return bool(_REPLY_PREFIX_RE.match(decode_words(subject or '', None, MAX_SUBJECT_RAW)))


def synthetic_message_id(from_address, date_value, subject, recipients, internal=None,
                         in_reply_to='', references=()):
    """Fallback key for a message without a usable Message-ID.

    Built only from what every mailbox sees the same way: sender, sorted To/Cc,
    subject, the claimed Date, In-Reply-To and References, plus Gmail's
    internal date rounded down to the minute.

    Limits, stated honestly: two different messages with identical headers
    received within the same minute still share a key (the second is seen as
    a copy of the first); and the same message received by two mailboxes on
    either side of a minute boundary gets two keys (stored twice). The Gmail
    thread id is per mailbox, so it cannot be part of a cross-mailbox key.
    """
    minute = ''
    if internal is not None:
        minute = internal.replace(second=0, microsecond=0).isoformat()
    parts = [
        from_address or '', unfold(date_value, 512), unfold(subject, MAX_SUBJECT_RAW),
        ','.join(sorted(recipients or ())), in_reply_to or '', ' '.join(references or ()), minute,
    ]
    digest = hashlib.sha256('|'.join(parts).encode('utf-8', 'replace')).hexdigest()
    return f'synthetic:{digest}'


# --- dates -----------------------------------------------------------------

def parse_date(value):
    """Date header to an aware UTC datetime, or None. This is what the sender
    claims; Gmail's internal date is the trusted clock."""
    raw = unfold(value, 512)
    if not raw:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_timezone.utc)
    try:
        return parsed.astimezone(dt_timezone.utc)
    except (OverflowError, ValueError):
        return None


def internal_date(value):
    """Gmail ``internalDate`` (epoch milliseconds as a string) to a datetime."""
    try:
        millis = int(value)
    except (TypeError, ValueError):
        return None
    try:
        return datetime.fromtimestamp(millis / 1000, tz=dt_timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


# --- classification --------------------------------------------------------

def domain_in(domain, domains):
    """True when ``domain`` is one of ``domains`` or a subdomain of one."""
    domain = (domain or '').lower()
    if not domain:
        return False
    for item in domains:
        if domain == item or domain.endswith('.' + item):
            return True
    return False


def is_internal(address, internal_domains, internal_addresses=()):
    """An address in our own domains, or one of our extra sending addresses."""
    if not address:
        return False
    if address.address in internal_addresses or address.match_key in internal_addresses:
        return True
    return domain_in(address.domain, internal_domains)


# --- MIME ------------------------------------------------------------------

def _headers_of(part, flags=None):
    out = {}
    headers = (part or {}).get('headers') or ()
    if not isinstance(headers, (list, tuple)):
        return out
    for index, item in enumerate(headers):
        if index >= MAX_HEADER_ENTRIES:
            if flags is not None:
                flags.add(FLAG_BOUNDED)
            break
        if not isinstance(item, dict):
            continue
        name = str(item.get('name') or '')[:100].lower()
        if name:
            out.setdefault(name, []).append(item.get('value') or '')
    return out


def _b64url(data, limit=MAX_PART_BYTES):
    if not data:
        return b''
    data = str(data)[: (limit * 4) // 3 + 8]
    try:
        return base64.urlsafe_b64decode(data + '=' * (-len(data) % 4))[:limit]
    except (binascii.Error, ValueError):
        return b''


def _charset(part_headers):
    ctype = ' '.join(str(v) for v in part_headers.get('content-type', ['']))[:1000]
    found = re.search(r'charset\s*=\s*"?([A-Za-z0-9_\-:.]{1,40})"?', ctype, re.IGNORECASE)
    return found.group(1) if found else 'utf-8'


def _decode_part_text(part):
    body = (part or {}).get('body') or {}
    data = _b64url(body.get('data') if isinstance(body, dict) else None)
    if not data:
        return ''
    charset = _charset(_headers_of(part))
    for candidate in (charset, 'utf-8'):
        try:
            text = data.decode(candidate, errors='replace')
            return clean(text)
        except (LookupError, TypeError, ValueError):
            continue
    return clean(data.decode('latin-1', errors='replace'))


def walk_parts(payload, flags=None):
    """The MIME parts of a payload, iteratively, depth-first in document
    order, at most ``MAX_MIME_DEPTH`` deep and ``MAX_MIME_PARTS`` parts."""
    if not isinstance(payload, dict):
        return
    stack = [(payload, 0)]
    seen = 0
    while stack:
        part, depth = stack.pop()
        seen += 1
        if seen > MAX_MIME_PARTS:
            if flags is not None:
                flags.add(FLAG_BOUNDED)
            return
        yield part
        children = part.get('parts') or ()
        if not isinstance(children, (list, tuple)) or not children:
            continue
        if depth + 1 > MAX_MIME_DEPTH:
            if flags is not None:
                flags.add(FLAG_BOUNDED)
            continue
        for child in reversed(children[:MAX_MIME_PARTS]):
            if isinstance(child, dict):
                stack.append((child, depth + 1))


_RAW_TAGS = {'script', 'style', 'title'}   # what stands inside is no markup
_RAW_END = {name: re.compile(rf'</{name}(?=[\s/>])', re.IGNORECASE | re.ASCII) for name in _RAW_TAGS}
_TAG_NAME = re.compile(r'[^\s/>]{1,50}')
_HEAD_TAGS = {'base', 'basefont', 'bgsound', 'link', 'meta', 'noscript', 'template'}
_BREAK_TAGS = {'br', 'p', 'div', 'tr', 'li', 'h1', 'h2', 'h3', 'h4', 'table'}
# '<' then anything but '<' or '>', then '>': it cannot overlap itself, so the
# scan is linear even on a run of unclosed '<' (the old '<[^>]+>' was not).
MAX_HTML_CHARS = 128 * 1024
MUCH_LEFT_OUT = 200          # letters and digits


def _tag_end(value, start):
    """Index of the '>' that closes the tag opened at ``start``, skipping '>'
    inside quoted attribute values; -1 when the tag never closes. Linear."""
    quote = None
    i, n = start + 1, len(value)
    while i < n:
        ch = value[i]
        if quote:
            j = value.find(quote, i)
            if j == -1:
                return -1
            i, quote = j + 1, None
            continue
        if ch in '"\'':
            quote = ch
        elif ch == '>':
            return i
        elif ch == '<':
            return -2          # a new '<' before any '>': not a tag after all
        i += 1
    return -1


def _html_pieces(value):
    """('text', text), ('open' | 'close', name, tag) and ('style', css, tag) in the order of the mail, in one linear
    pass. Comments are dropped; '>' inside a quoted attribute does not end a tag. ('odd',): not readable as HTML."""
    pos, n = 0, len(value)
    while pos < n:
        lt = value.find('<', pos)
        if lt == -1:
            yield 'text', value[pos:]
            return
        if lt > pos:
            yield 'text', value[pos:lt]
        after = value[lt + 1:lt + 3]
        if value.startswith('<!--', lt):
            close = value.find('-->', lt + 4)
            if close == -1:
                return
            pos = close + 3
            continue
        if after[:1] in ('!', '?') or after[:1] == '/' and not after[1:].isalpha():
            close = value.find('>', lt)     # a browser drops it as a comment
            if close == -1:
                return
            pos = close + 1
            continue
        if not after[:1].isalpha() and after[:1] != '/':
            yield 'text', '<'               # text ("x < y"), as in browsers
            pos = lt + 1
            continue
        end = _tag_end(value, lt)
        if end == -1:
            return                          # unclosed tag: the rest is not readable markup
        if end == -2:
            yield ('odd',)
            yield 'text', '<'
            pos = lt + 1
            continue
        pos = end + 1
        tag = value[lt + 1:end].strip()
        closing = tag.startswith('/')
        tag = tag.lstrip('/')
        name = _TAG_NAME.match(tag)[0].lower()
        if not closing and name in _RAW_TAGS:
            close = _RAW_END[name].search(value, pos)
            raw_end = close.start() if close else n
            if name == 'style':
                yield 'style', value[pos:raw_end], tag
            pos = raw_end
            continue
        yield 'close' if closing else 'open', name, tag


def _letters(text):
    return sum(ch.isalnum() for ch in text)


def html_to_text(value, flags=None, seen=None):
    """Visible text of HTML. Script, style and head are dropped, and so is text
    that the mail hides from its reader (``visible_html``); block tags become
    line breaks. At most ``MAX_HTML_CHARS`` are read (the stored text is capped
    at 64 KB anyway).

    ``flags`` gets FLAG_BODY_UNCLEAR when text was kept although its styling
    cannot be judged, and FLAG_BODY_LEFT_OUT when much text was left out.
    ``seen`` gets the 'links' and picture texts ('alts') of the mail."""
    value = value or ''
    unclear, left_out = len(value) > MAX_HTML_CHARS, 0
    pieces = list(_html_pieces(value[:MAX_HTML_CHARS]))
    styles = []
    for piece in pieces:
        if piece[0] == 'style':
            given = attributes_of('style', piece[2])
            if given.get('media', 'all').strip().lower() in ('', 'all') and 'css' in given.get('type', 'css').lower():
                styles.append(piece[1])
            else:
                unclear = True
    hidden, in_head, out = Hidden(styles), False, []
    for at, piece in enumerate(pieces):
        kind = piece[0]
        if kind == 'text':
            text = html.unescape(piece[1])
            if in_head or hidden.now:
                left_out += _letters(text)
            else:
                out.append(text)
                unclear = unclear or hidden.unsure and not text.isspace()
        elif kind == 'odd':
            unclear = True
        elif kind in ('open', 'close'):
            name, tag = piece[1:]
            if name == 'head':
                in_head = kind == 'open' and not tag.endswith('/')
                continue
            # Any tag that has no place in a head ends one that was never closed, as in browsers.
            in_head = in_head and (kind == 'close' or name in _HEAD_TAGS)
            if in_head:
                continue
            out.append('\n' if name in _BREAK_TAGS else ' ')
            if kind == 'close':
                hidden.end(name)
                continue
            attributes = attributes_of(name, tag)
            if seen is not None and name in ('a', 'img'):
                seen.setdefault('links' if name == 'a' else 'alts', set()).add(
                    attributes.get('href' if name == 'a' else 'alt', '').strip())
            hidden.start(name, attributes, cut=len(tag) > MAX_TAG)
            if hidden.too_deep:     # nobody writes this; the text so far is kept
                left_out += sum(_letters(one[1]) for one in pieces[at:] if one[0] == 'text')
                break
    if flags is not None:
        flags.update({FLAG_BODY_UNCLEAR} if unclear else (), {FLAG_BODY_LEFT_OUT} if left_out >= MUCH_LEFT_OUT else ())
    lines = [_WS_RE.sub(' ', line).strip() for line in ''.join(out).splitlines()]
    return '\n'.join(line for line in lines if line)


def _starts_older_mail(lines, at):
    first = lines[at].strip()[:600]
    if _HEADER_FROM_RE.match(first):
        following = [line for line in (row.strip() for row in lines[at + 1:at + 9]) if line][:4]
        return sum(bool(_HEADER_NEXT_RE.match(line[:600])) for line in following) >= 2
    joined = ''
    for line in lines[at:at + 3]:
        joined = f'{joined} {line.strip()[:600]}'.strip()
        if len(joined) > 900 or not first:
            return False
        if joined.endswith((':', '：')) and _WROTE_RE.match(joined):
            return True
    return False


def _own_text_below(lines) -> bool:
    """Whether somebody wrote below or between the '>' lines of an older mail. What stands under a signature
    line does not count, and neither does the introduction of a still older mail."""
    quoted = False
    for at, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith('>'):
            quoted = True
        elif quoted and stripped == '--':
            return False
        elif quoted and _letters(stripped[:600]) and not _QUOTE_INTRO_RE.match(stripped[:600]) and not _starts_older_mail(lines, at):
            return True
    return False


def strip_quoted(text, flags=None):
    """Drop quoted history: lines starting with '>' and everything after a
    reply introduction such as 'On ... wrote:' or an older mail's header, in
    English, German, Thai and a few more languages.

    With nothing above it the older mail is all there is (a forwarded mail, or
    an answer written below), so it stays, and ``flags`` gets
    FLAG_BODY_QUOTED_FIRST: its words need not be the sender's. An answer written
    below or between the lines of an older mail is dropped with it, and ``flags``
    gets FLAG_BODY_LEFT_OUT."""
    kept = []
    lines = (text or '').splitlines()
    written = False     # a line above that is neither blank nor part of an older mail's header
    for at, line in enumerate(lines):
        stripped = line.strip()
        older = len(stripped) <= 600 and bool(_QUOTE_INTRO_RE.match(stripped)) or _starts_older_mail(lines, at)
        if older and written:
            if flags is not None and _own_text_below(lines[at:]):
                flags.add(FLAG_BODY_LEFT_OUT)
            break
        if stripped.startswith('>'):
            continue
        if older and flags is not None:
            flags.add(FLAG_BODY_QUOTED_FIRST)
        first = stripped[:600]
        written = written or bool(stripped) and not older and not _HEADER_NEXT_RE.match(first) and not _HEADER_FROM_RE.match(first)
        kept.append(line.rstrip())
    while kept and not kept[-1].strip():
        kept.pop()
    return '\n'.join(kept).strip()


_LINK_IN_PLAIN_RE = re.compile(r'<((?:https?://|mailto:|tel:)[^<>\s]{1,2000})>', re.IGNORECASE)
_PICTURE_IN_PLAIN_RE = re.compile(r'\[(?:cid:[\w.@$-]{1,200}|(?:image: )?([^\[\]]{0,300}))\]')
_NUMBERED_RE = re.compile(r'^\s{0,20}\d{1,3}[.)]\s', re.MULTILINE)


def _words_only(text):
    """Letters, their marks and digits, without anything that wrapping and formatting change."""
    text = unicodedata.normalize('NFKC', _NUMBERED_RE.sub('', text))
    return ''.join(ch for ch in text if ch.isalnum() or not ch.isascii() and unicodedata.category(ch)[0] == 'M').casefold()


def _compare_versions(plain, rich, flags):
    """A mail with a text and an HTML version: its reader sees the HTML, we store the text. When the two do
    not say the same, no word of the text is proof of what the reader saw, and ``flags`` says so."""
    seen, about_rich = {}, set()
    try:
        shown = strip_quoted(html_to_text(rich, about_rich, seen))
        links = seen.get('links', set())
        alts = {_words_only(alt) for alt in seen.get('alts', ())}
        text = _LINK_IN_PLAIN_RE.sub(lambda m: ' ' if m[1] in links else m[0], plain)
        text = _PICTURE_IN_PLAIN_RE.sub(lambda m: ' ' if m[1] is None or _words_only(m[1]) in alts else m[0], text)
        text, shown = _words_only(text), _words_only(shown)
    except Exception:
        flags.add(FLAG_BODY_UNCLEAR)
        return
    flags.update(about_rich & BODY_FLAGS)
    if text == shown:
        return
    if text in shown and len(shown) - len(text) >= MUCH_LEFT_OUT:
        flags.add(FLAG_BODY_LEFT_OUT)   # often "this mail needs a browser"
    else:
        flags.add(FLAG_BODY_UNCLEAR)


def extract_body_text(payload, limit=MAX_BODY_CHARS, flags=None):
    """Plain text of a ``format=full`` payload: text/plain preferred, else
    text/html converted; quoted history stripped; capped at ``limit``.
    Bounded and iterative; never raises. ``flags`` gets, besides the bounds that
    were hit, the ``BODY_FLAGS``: what a reader of this text has to know."""
    plain, rich = [], []
    size = 0
    found = set()
    try:
        for part in walk_parts(payload or {}, found):
            mime = str(part.get('mimeType', '')).lower()[:100]
            if part.get('filename'):
                continue
            if mime not in ('text/plain', 'text/html'):
                continue
            text = _decode_part_text(part)
            size += len(text)
            (plain if mime == 'text/plain' else rich).append(text)
            if size > 4 * MAX_PART_BYTES:
                found.add(FLAG_BOUNDED)
                break
        if plain:
            text = strip_quoted('\n'.join(plain), found)
            if rich:
                _compare_versions(text, '\n'.join(rich), found)
        elif rich:
            text = strip_quoted(html_to_text('\n'.join(rich), found), found)
        else:
            text = ''
        text = clean(text, limit, found)
        if found & {FLAG_BOUNDED, FLAG_TRUNCATED}:
            found.add(FLAG_BODY_LEFT_OUT)
    except Exception:
        found.add('body_unreadable')
        text = ''
    if flags is not None:
        flags.update(found)
    return text


def attachment_metadata(payload, gmail_id='', flags=None):
    """Filename, type, size and Gmail ids of each attachment; inline images skipped."""
    out = []
    for part in walk_parts(payload or {}, flags):
        filename = part.get('filename') or ''
        body = part.get('body') or {}
        if not filename or not isinstance(body, dict) or not body.get('attachmentId'):
            continue
        headers = _headers_of(part)
        disposition = ' '.join(str(v) for v in headers.get('content-disposition', ['']))[:200].lower()
        mime = str(part.get('mimeType', '')).lower()
        if mime.startswith('image/') and disposition.startswith('inline'):
            continue
        try:
            size = int(body.get('size') or 0)
        except (TypeError, ValueError):
            size = 0
        out.append({
            'filename': clean(decode_words(filename, flags, 1024), MAX_FILENAME, flags),
            'mime_type': clean(mime, 100),
            'size': max(0, min(size, 2 ** 40)),
            'gmail_message_id': clean(gmail_id, MAX_GMAIL_ID),
            'attachment_id': clean(body.get('attachmentId'), 512),
        })
        if len(out) >= MAX_ATTACHMENTS:
            if flags is not None:
                flags.add(FLAG_BOUNDED)
            break
    return out


# --- the parsed message ----------------------------------------------------

@dataclass
class ParsedMessage:
    gmail_id: str
    gmail_thread_id: str
    label_ids: list
    internal_date: object             # Gmail's clock: the trusted time
    message_id: str
    message_id_synthetic: bool
    in_reply_to: str
    references: list
    conversation_key: str
    subject: str
    subject_normalised: str
    is_reply: bool
    sent_at: object                   # Gmail's internal date; None when Gmail gave none
    claimed_date: object              # the Date header, as claimed by the sender
    from_address: object              # Address or None
    to: list = field(default_factory=list)
    cc: list = field(default_factory=list)
    reply_to: list = field(default_factory=list)
    list_id: str = ''
    precedence: str = ''
    auto_submitted: str = ''
    crm_email_id: str = ''
    attachments: list = field(default_factory=list)
    defects: list = field(default_factory=list)
    flags: set = field(default_factory=set)
    overflow: list = field(default_factory=list)   # addresses past the cap, from a cheap scan
    dkim_pass_domains: list = field(default_factory=list)   # from Gmail's own Authentication-Results

    @property
    def has_attachments(self):
        return bool(self.attachments)

    @property
    def sent_label(self):
        """Gmail's SENT label on this mailbox's copy: sent from this mailbox."""
        return 'SENT' in self.label_ids

    def participants(self):
        """(role, Address) pairs; Bcc is never read."""
        out = []
        if self.from_address is not None:
            out.append(('from', self.from_address))
        for role, items in (('to', self.to), ('cc', self.cc), ('reply_to', self.reply_to)):
            for item in items:
                out.append((role, item))
        return out

    def addresses(self):
        seen, out = set(), []
        for _, item in self.participants():
            if item.address not in seen:
                seen.add(item.address)
                out.append(item)
        return out

    @property
    def is_bulk(self):
        """Mailing lists, bulk senders and auto-replies are never captured."""
        if self.list_id:
            return True
        if self.precedence.lower() in ('bulk', 'list', 'junk'):
            return True
        auto = self.auto_submitted.lower()
        return bool(auto) and auto != 'no'

    def sorted_flags(self):
        return sorted(self.flags)


_DKIM_DOMAIN = r'([a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?)'
_DKIM_HEADER_D = re.compile(r'(?:^|[\s(])header\.d=' + _DKIM_DOMAIN + r'(?=$|[\s;)])')
_DKIM_HEADER_I = re.compile(r'(?:^|[\s(])header\.i=([^\s;()]{1,320})')
_DKIM_DOMAIN_ONLY = re.compile(_DKIM_DOMAIN + '$')


def _dkim_signing_domain(part):
    """The signing domain of one ``dkim=pass`` result: ``header.d`` when
    present, else the part of ``header.i`` after its last ``@`` (Gmail writes
    ``header.i=@domain``). The local part of ``header.i`` is never read: the
    signer chooses it freely ("header.i=ourco.example@other.example" is
    other.example). Comments in parentheses are dropped first."""
    part = re.sub(r'\([^()]*\)', ' ', part)
    found = _DKIM_HEADER_D.search(part)
    if found:
        return found.group(1)
    found = _DKIM_HEADER_I.search(part)
    if not found or '@' not in found.group(1):
        return ''
    domain = found.group(1).rsplit('@', 1)[1]
    return domain if _DKIM_DOMAIN_ONLY.match(domain) else ''


def gmail_dkim_pass_domains(values):
    """Domains with dkim=pass in the first Authentication-Results header,
    only when Gmail itself wrote it (authserv-id mx.google.com). Gmail adds its
    own header on top; one a sender wrote further down is never read.

    Only the signing domain counts (``_dkim_signing_domain``). Quoted strings
    and comments are taken out before the header is split: a sender chooses
    what stands in them. Whether a quote inside a comment counts as one is read
    both ways, and only a domain that both readings give is taken."""
    if not values:
        return []
    first = clean(unfold(values[0], 4096))
    one, other = (_pass_domains(_without_quoted(first, quotes_in_comments)) for quotes_in_comments in (True, False))
    return [domain for domain in one if domain in other][:5]


def _without_quoted(value, quotes_in_comments):
    """A header without its quoted strings and (nested) comments. After one that never closes nothing is left."""
    kept, depth, quoted, at = [], 0, False, 0
    while at < len(value):
        ch = value[at]
        if ch == '\\' and (quoted or depth):
            at += 2
            continue
        if quoted:
            quoted = ch != '"'
        elif ch == '"' and (not depth or quotes_in_comments):
            quoted = True
        elif ch == '(':
            depth += 1
            kept.append(' ')
        elif ch == ')' and depth:
            depth -= 1
        elif not depth:
            kept.append(ch)
        at += 1
    return ''.join(kept)


def _pass_domains(header):
    head, *results = header.split(';')
    if head.strip().lower() != 'mx.google.com':
        return []
    out = []
    for part in results:
        part = part.strip().lower()
        if not part.startswith('dkim=pass'):
            continue
        domain = _dkim_signing_domain(part)
        if domain and domain not in out:
            out.append(domain)
    return out


def sender_is_proven(from_address, pass_domains):
    """Whether a valid signature belongs to the domain of the From address, or
    to its parent or a part of it (DMARC's relaxed alignment). Anybody can
    write any From address; only the owner of the domain can sign for it."""
    from .rules import is_public_suffix
    sender = address_domain((from_address or '').lower())
    return bool(sender) and any(
        not is_public_suffix(domain) and (domain_in(sender, (domain,)) or domain_in(domain, (sender,)))
        for domain in pass_domains or () if isinstance(domain, str) and domain)


def _first(headers, name):
    values = headers.get(name.lower()) or []
    return values[0] if values else ''


def parse_gmail_message(message):
    """Turn a Gmail API message dict into a ``ParsedMessage``. Never raises."""
    try:
        return _parse(message if isinstance(message, dict) else {})
    except Exception:
        # Last line of defence: a message we cannot read at all still gets a
        # stable key, so it is counted as malformed and never silently lost.
        message = message if isinstance(message, dict) else {}
        gid = clean(message.get('id'), MAX_GMAIL_ID)
        key = _hash_id('unreadable', f'{gid}|{message.get("internalDate")}')
        return ParsedMessage(
            gmail_id=gid, gmail_thread_id='', label_ids=[], internal_date=None,
            message_id=key, message_id_synthetic=True, in_reply_to='', references=[],
            conversation_key=key, subject='', subject_normalised='', is_reply=False,
            sent_at=None, claimed_date=None, from_address=None,
            defects=['unreadable message'], flags={FLAG_SYNTHETIC_ID},
        )


def _parse(message):
    payload = message.get('payload') or {}
    if not isinstance(payload, dict):
        payload = {}
    flags = Flags()
    headers = _headers_of(payload, flags)
    defects = []

    from_list = parse_address_list(_first(headers, 'From'), flags)
    if len(headers.get('from', [])) > 1:
        defects.append('several From headers')
    from_address = from_list[0] if from_list else None
    if from_address is None:
        defects.append('no From address')
    elif not from_address.valid:
        defects.append('malformed From address')

    to_raw = ', '.join(str(v) for v in headers.get('to', [])[:5])
    cc_raw = ', '.join(str(v) for v in headers.get('cc', [])[:5])
    to = parse_address_list(to_raw, flags)
    cc = parse_address_list(cc_raw, flags)
    overflow = []
    if len(to) >= MAX_ADDRESSES or len(cc) >= MAX_ADDRESSES:
        listed = {a.address for a in to + cc}
        overflow = [a for a in scan_addresses(to_raw) + scan_addresses(cc_raw)
                    if a.address not in listed and a.valid]
    reply_to = parse_address_list(_first(headers, 'Reply-To'), flags)
    for group in (to, cc, reply_to):
        if any(not a.valid for a in group):
            defects.append('malformed recipient address')
            break

    raw_subject = bound(_first(headers, 'Subject'), MAX_SUBJECT_RAW, flags)
    subject = clean(decode_words(raw_subject, flags, MAX_SUBJECT_RAW), MAX_SUBJECT, flags)
    date_value = bound(_first(headers, 'Date'), 512, flags)
    claimed = parse_date(date_value)
    gmail_internal = internal_date(message.get('internalDate'))
    if claimed is None and date_value:
        defects.append('unparseable Date')
    if claimed is not None and gmail_internal is not None and abs(claimed - gmail_internal) > DATE_MISMATCH:
        flags.add(FLAG_DATE_MISMATCH)
    # Gmail's clock only. Without it the engine uses the time of capture; the
    # sender's Date never drives retention or the conversation clocks.
    sent_at = gmail_internal
    if gmail_internal is None:
        flags.add(FLAG_NO_INTERNAL_DATE)

    references = parse_id_list(' '.join(str(v) for v in headers.get('references', [])[:5]), flags)
    in_reply_to_ids = parse_id_list(_first(headers, 'In-Reply-To'), flags)
    in_reply_to = in_reply_to_ids[0] if in_reply_to_ids else ''

    raw_message_id = _first(headers, 'Message-ID')
    message_id = normalise_message_id(raw_message_id)
    if message_id and is_placeholder_message_id(raw_message_id):
        message_id = ''
        flags.add(FLAG_PLACEHOLDER_ID)
    synthetic = False
    if not message_id:
        recipients = [a.address for a in to + cc]
        message_id = synthetic_message_id(
            from_address.address if from_address else '', date_value, raw_subject, recipients,
            gmail_internal, in_reply_to, references,
        )
        synthetic = True
        flags.add(FLAG_SYNTHETIC_ID)
        defects.append('no Message-ID')

    references = [r for r in references if r != message_id]
    if in_reply_to == message_id:
        in_reply_to = ''

    label_ids = message.get('labelIds') or []
    if not isinstance(label_ids, (list, tuple)):
        label_ids = []
    if len(label_ids) > MAX_LABELS:
        flags.add(FLAG_BOUNDED)
    label_ids = [clean(x, MAX_GMAIL_ID) for x in label_ids[:MAX_LABELS]]
    gmail_id = clean(message.get('id'), MAX_GMAIL_ID)

    return ParsedMessage(
        gmail_id=gmail_id,
        gmail_thread_id=clean(message.get('threadId'), MAX_GMAIL_ID),
        label_ids=label_ids,
        internal_date=gmail_internal,
        message_id=message_id,
        message_id_synthetic=synthetic,
        in_reply_to=in_reply_to,
        references=references,
        conversation_key=conversation_key(message_id, in_reply_to, references),
        subject=subject,
        subject_normalised=normalise_subject(raw_subject, flags),
        is_reply=is_reply_subject(raw_subject),
        sent_at=sent_at,
        claimed_date=claimed,
        from_address=from_address,
        to=to,
        cc=cc,
        reply_to=reply_to,
        list_id=clean(unfold(_first(headers, 'List-Id'), 1024), 200),
        precedence=clean(unfold(_first(headers, 'Precedence'), 200), 40),
        auto_submitted=clean(unfold(_first(headers, 'Auto-Submitted'), 200), 40),
        crm_email_id=clean(unfold(_first(headers, 'X-BMAsia-Email-ID'), 512), 120),
        attachments=attachment_metadata(payload, gmail_id, flags),
        defects=defects,
        flags=set(flags),
        overflow=overflow,
        dkim_pass_domains=gmail_dkim_pass_domains(headers.get('authentication-results', [])),
    )
