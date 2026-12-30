"""Decides, without any model, whether a captured message may be read and which company it is about.

``skipped``     never sent to the model: private, internal, automated or confidential mail.
``for_person``  the company or the sender is not certain; nothing is created, a person looks.
``read``        exactly one company, from what capture and people have already matched.

The rules are asked again right before anything is stored, because a private label or a
never-rule can arrive while the model is reading.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from agent_inbox.message_ids import canonical_message_id, gmail_ref_problem
from agent_inbox.models import BODY_MAX
from agent_inbox.validation import normalise_for_quote
from crm_app.models import Company, Contact
from mail_capture import conf as capture_conf
from mail_capture.credentials import never_mailboxes
from mail_capture.models import CompanyDomain
from mail_capture.parse import Address, domain_in, is_internal, match_key, sender_is_proven
from mail_capture.rules import SKIP_SYSTEM_LABELS, is_freemail, message_rule_action
from mail_capture.snapshot import load_rules
from mail_to_crm.blanking import blank, blank_under, visible
from mail_to_crm.words import above_greeting, case_topic_for

READ, SKIPPED, FOR_PERSON = 'read', 'skipped', 'for_person'

_AUTOMATED_SENDER = re.compile(
    r'^(?:no|not|do[._-]?not)[._-]?reply|noreply|^(?:mailer-daemon|postmaster|bounces?|notifications?|notify|alerts?'
    r'|newsletters?|news|marketing|mailing|campaigns?|updates?|automailer|auto-?confirm|system)(?:[+._-]|$)', re.IGNORECASE)
_AUTOMATED_SUBJECT = re.compile(
    r'^\s*(?:auto(?:matic)?[ -]?(?:reply|response|antwort)|out of (?:the )?office|undeliver(?:able|ed)|delivery status|mail delivery'
    r'|returned mail|failure notice|(?:accepted|declined|tentative|invitation|updated invitation|cancell?ed event)\s*:'
    r'|read:|automatische (?:antwort|nachricht)|abwesenheits(?:notiz|meldung|nachricht|benachrichtigung|assistent)'
    r'|(?:abwesenheit|abwesend|nicht im (?:büro|haus))\s*(?:$|[:,(–-]|\d|(?:vom|von|bis|ab|am|wegen)\b)|unzustellbar|(?:zustellung|übermittlung) fehlgeschlagen'
    r'|(?:angenommen|abgelehnt|zugesagt|abgesagt|einladung|gelesen)\s*:|ตอบกลับอัตโนมัติ|ข้อความอัตโนมัติ|ไม่อยู่ที่ทำงาน)', re.IGNORECASE)
_NEWSLETTER = re.compile(  # the footer of a mailing; not a client who wants to "unsubscribe from the service"
    r'\bunsubscribe(?: here\b|\b[^\n]{0,30}(?:\blink\b|https?:|from (?:this|these|future|our) '
    r'(?:e-?mails?|mailings?|newsletters?|(?:mailing )?lists?|messages?|updates)\b))|(?:click|tap|link)[^\n]{0,60}\bunsubscribe\b'
    r'|\bto unsubscribe\b[ ,:]*(?:please )?(?:click|reply|visit|follow)'
    r'|\bopt[ -]out (?:of|from) (?:receiving|(?:this|these|future|our) (?:e-?mails?|mailings?|newsletters?|(?:mailing )?lists?|messages?))\b|view (?:this (?:email|message) )?in (?:your |a )?browser'
    r'|manage (?:(?:your )?email|your) preferences'
    # German: a line with nothing else, or the newsletter, the wish to leave it and a link in one line
    r'|^[^\w\n]{0,10}(?:hier|jetzt|newsletter|vom newsletter) (?:abmelden|abbestellen|austragen)[^\w\n]{0,10}$'
    r'|\b(?:newsletter|verteiler|mailingliste|e-?mails?)\b[^\n]{0,60}\b(?:abmelden|abzumelden|abbestellen|abzubestellen|austragen|auszutragen)\b'
    r'[^\n]{0,30}(?:\bhier\b|\bklick\w*|https?:)'
    r'|\bkeine\b[^\n]{0,40}\b(?:newsletter|e-?mails?|nachrichten)\b[^\n]{0,20}\bmehr (?:erhalten|bekommen|empfangen)\b'
    r'|\bklick\w* [^\n]{0,60}\b(?:newsletter|verteiler|mailingliste|e-?mails?)\b[^\n]{0,30}\b(?:abmelden|abzumelden|abbestellen|abzubestellen|austragen)\b'
    r'|(?:im|in ihrem) browser (?:ansehen|anzeigen|öffnen)|ยกเลิกการรับ(?:ข่าวสาร|อีเมล|จดหมาย)|เลิกรับข่าวสาร', re.IGNORECASE | re.MULTILINE)
# One word at the very end of a mail is the link of a mailing, but only below a text. Alone or after "Hello" it is a wish.
_LAST_WORD = re.compile(r'\n[^\w\n]{0,10}(?:unsubscribe|abmelden|abbestellen)[^\w\n]{0,10}\s*\Z', re.IGNORECASE)
_SALUTATION = re.compile(
    r'^\W*(?:hello|hi|dear|good (?:morning|afternoon|day)|hallo|guten (?:tag|morgen)|sehr geehrte\w*|liebe\w*|danke|thanks?|thank you)\b'
    r'[^\n]{0,60}$', re.IGNORECASE)
# A mail that names one of these is never taken for a mailing or for a private resignation.
_NAMES_THE_SERVICE = re.compile(
    r'\b(?:contracts?|agreements?|(?:music)?services?|subscriptions?|(?:musik|wartungs|service|miet|dauer)?vertr(?:ag|äge)\w*'
    r'|(?:musik)?dienst(?:e|es|leistung\w*)?|(?:musik)?abos?|abonnements?)\b'
    r'|สัญญา(?!จ้าง)|บริการ', re.IGNORECASE)
_CANCELS = re.compile(r'\bcancel\w*|\bterminat(?:e|ed|ing|ion)\b|(?<!an)kündig\w*|บอกเลิก|ยกเลิก(?!การรับ)', re.IGNORECASE)
_CONFIDENTIAL_SUBJECT = re.compile(
    r'\b(?:salar(?:y|ies)|payroll|pay ?slips?|wages?|bonus(?:es)?|(?-i:HR)|human resources|employment (?:contract|agreement|offer)'
    r'|resignation|severance|termination of employment|disciplinary|performance review|(?:sick|annual|maternity) leave'
    r'|leave request|medical certificate|job application|curriculum vitae|recruitment|work permit'
    r'|shareholders?|dividends?|company valuation|exit (?:share|package)|sale of the company|share transfer'
    r'|bank statements?|online banking|e-?banking|bank loan|credit facility'
    r'|password|passcode|(?:verification|one[- ]time) codes?|otp'
    r'|passwor(?:t|te)|kennwort|bestätigungscodes?|kontoauszug|kontoauszüge|darlehen'
    r'|geh(?:a|ä)lt(?:er|s\w*)?|lohn(?:abrechnung\w*|erhöhung|zahlung)?|arbeits(?:vertrag\w*|verhältnis\w*|zeugnis|unfähigkeit\w*)'
    r'|kündigung meine[rs] stelle|abmahnung|abfindung|krank(?:meldung|schreibung)|urlaubsantrag|elternzeit|bewerbung(?! um musik)|lebenslauf'
    r'|gesellschafter\w*|dividenden?|firmenverkauf|unternehmenswert)\b'
    r'|เงินเดือน|สลิปเงินเดือน|ลาออก|สัญญาจ้าง|ใบลา|ผู้ถือหุ้น|เงินปันผล|รหัสผ่าน|ใบอนุญาตทำงาน', re.IGNORECASE)
_CONFIDENTIAL_BODY = re.compile(
    r'\b(?:salar(?:y|ies)(?! surveys?)|my (?:pay(?! ?phone)|wages?)|payroll|pay ?slips?|I (?:hereby |am |have |will |want to |would like to )?resign(?:ed|ing)?|(?:quit|leave) my job'
    r'|employment (?:contract|agreement)|letter of resignation|severance pay|disciplinary (?:action|hearing)'
    r'|shareholders? (?:agreement|meeting|loan)|exit (?:share|package)|sale of the company'
    r'|(?:passport|id card) (?:scan|copy|photo)|(?:scan|copy|photo) of (?:my|your|his|her|their|the) (?:passport|id card)'
    r'|medical (?:certificate|reports?|records?(?! (?:archive|room|office|department|area)))|sick note|(?:my|his|her|their) diagnosis|diagnosed with'
    r'|(?:mein|dein|ihr|sein|unser)e?s? (?:gehalt|gehälter|lohn)|gehalts\w+|gehaltserhöhung|lohn(?:abrechnung\w*|erhöhung)|arbeits(?:vertrag\w*|verhältnis\w*|unfähigkeit\w*)'
    r'|ich verdiene|kündige (?:hiermit )?(?:meine stelle|meinen job|meine anstellung)|(?:meine stelle|meinen job|meine anstellung) (?:\w+ ){0,2}(?:ge)?kündig\w*'
    r'|abmahnung|abfindung|krank(?:meldung|schreibung|geschrieben)|gesellschafter(?:versammlung|vertrag|darlehen)'
    r'|(?:reisepass|ausweis)kopie|(?:kopie|scan) (?:meines|seines|ihres|des) (?:reisepass|ausweis|personalausweis)\w*|ärztliches? \w+)\b'
    r'|เงินเดือน|สลิปเงินเดือน|หนังสือลาออก|(?:ขอ|จะ|ดิฉัน|ผม)ลาออก|ลาออกจากงาน|ใบลา(?:ป่วย|ออก|พัก)|ลาป่วย|ขอหยุดงาน|(?<!พนักงาน)ขอลา(?:งาน|กิจ|พักร้อน)|ค่าจ้างเดือน|ใบรับรองแพทย์|สัญญาจ้างงาน|ผู้ถือหุ้น|เงินปันผล', re.IGNORECASE)
# Somebody gives up their own job, unless the mail names a contract or a service.
_RESIGNS = re.compile(r'kündig\w*[^.\n]{0,60}\bletzte[rn]? arbeitstag\b|\bletzte[rn]? arbeitstag[^.\n]{0,60}kündig\w*', re.IGNORECASE)
_FORWARD_SUBJECT = re.compile(r'^\s*(?:fwd?|wg|tr|rv|i|ส่งต่อ)\s*[:：]', re.IGNORECASE)
_FORWARD_BODY = re.compile(
    r'^[ \t>*]*(?:-{2,}\s*(?:Forwarded message|Weitergeleitete Nachricht|ข้อความที่ส่งต่อ|Message transféré|Mensaje reenviado)\s*-{2,}'
    r'|Begin forwarded message:|Anfang der weitergeleiteten Nachricht:)', re.IGNORECASE | re.MULTILINE)
_WORD = re.compile(r'\w')


@dataclass(frozen=True)
class Known:
    """The companies in the CRM as a mail may speak of them. Read once per run."""
    names: tuple = ()    # (name, company id, whether it counts only when written as a name)
    domains: dict = field(default_factory=dict)  # mail domain -> ids of the companies that use it


@dataclass(frozen=True)
class Rules:
    """What the screening compares a message with; read once per run and once more per message stored."""
    capture: tuple
    never: frozenset
    allowed: frozenset
    known: Known = field(default_factory=Known)


@dataclass(frozen=True)
class Screened:
    status: str
    reason: str = ''
    company: Company | None = None
    known_sender: bool = False
    proven: bool = False       # the mail server vouches for the sender's address
    text: str = ''             # what the model reads and what is stored: secrets blanked
    parts: tuple = ()          # the original sender line, subject and body, to check quotes against


def current_rules(known=None) -> Rules:
    from mail_to_crm import conf
    return Rules(load_rules(), frozenset(never_mailboxes()), conf.mailboxes(), known_companies() if known is None else known)


def _plain(text) -> str:
    return normalise_for_quote(text).casefold()


# What a company is, not what it is called. "Seaview" is the telling part of "Seaview Hotel & Spa".
_KIND_WORDS = frozenset(
    'the a an and & by at of in on hotel hotels resort resorts spa spas restaurant restaurants bar bars cafe café coffee bistro club '
    'lounge kitchen grill bakery villa villas residence residences residency suites suite inn hostel lodge apartments serviced '
    'group holding holdings company co ltd limited plc inc llc corp corporation gmbh ag pte sdn bhd pty pt public international '
    'management hospitality properties property services service mall store stores shop shops retail fitness gym clinic hospital '
    'school office offices branch head thailand thai บริษัท จำกัด มหาชน โรงแรม ร้านอาหาร ร้าน'.split())
# One-word names that are also places or everyday words. Alone they say nothing; with a second word they count.
_COMMON_WORDS = frozenset(
    'bangkok phuket samui pattaya krabi huahin hua hin chiang mai asia asian singapore hong kong macau vietnam hanoi saigon '
    'indonesia bali jakarta malaysia philippines manila japan tokyo china india dubai maldives europe germany london siam sukhumvit '
    'silom sathorn riverside river beach bay sea ocean island garden gardens park city town central plaza tower square place point '
    'north south east west sunset sunrise sun moon star royal grand golden silver blue green red black white new old first one two '
    'three home house world global music sound lobby pool roof rooftop food fresh happy good best design studio press media house '
    'january february march april may june july august september october november december '
    'monday tuesday wednesday thursday friday saturday sunday '
    'example sample test support sales team info'.split())
_THAI = re.compile('[\u0e00-\u0e7f]')
_ADDRESS_IN_TEXT = re.compile(r'(?<![\w.+-])[\w.+-]{1,64}@((?:[\w-]{1,63}\.){1,8}[a-z]{2,24})(?![\w-])', re.IGNORECASE)


def _spoken_names(name) -> list:
    """The ways a mail may write this company name: (text, only when written as a name)."""
    whole = normalise_for_quote(name)
    words = whole.replace('(', ' ').replace(')', ' ').replace(',', ' ').split()
    core = [word for word in words if word.casefold().strip('.') not in _KIND_WORDS]
    found = []
    for text, few in ((whole, len(words)), (' '.join(core), len(core))):
        if few > 1 or (few == 1 and _THAI.search(text) and len(text) >= 6):
            found.append((text, len(text) < 8 or text != whole))
        elif few == 1 and len(text) >= 3 and text.casefold() not in _COMMON_WORDS | _KIND_WORDS:
            found.append((text, len(text) < 7))
    return found


def known_companies() -> Known:
    """Our own names (they stand in our signature) and shared mail providers are left out."""
    ours = {label.split()[0].casefold() for label, _ in Company._meta.get_field('billing_entity').choices or ()}
    names, domains = {}, {}
    for pk, *both in Company.objects.values_list('pk', 'name', 'legal_entity_name'):
        for name in filter(None, both):
            if _plain(name).split()[:1] and _plain(name).split()[0] not in ours:
                names.update(((text, pk, strict), None) for text, strict in _spoken_names(name))
    listed = [*CompanyDomain.objects.values_list('domain', 'company_id'),
              *((email.lower().rpartition('@')[2], pk) for email, pk in Contact.objects.values_list('email', 'company_id') if email)]
    internal = capture_conf.internal_domains()
    for domain, pk in listed:
        if domain and not is_freemail(domain) and not domain_in(domain, internal):
            domains.setdefault(domain, set()).add(pk)
    return Known(tuple(names), domains)


def _says_name(name, text) -> bool:
    at = text.find(name)
    while at >= 0:
        end = at + len(name)
        if _THAI.search(name):  # Thai puts no spaces between words
            return True
        if not (at and _WORD.match(text[at - 1])) and not (end < len(text) and _WORD.match(text[end])):
            return True
        at = text.find(name, at + 1)
    return False


def _group_of(company) -> tuple:
    """(ids of the company and those above it, their names)."""
    names, node, seen = [], company, set()
    while node is not None and node.pk not in seen:
        seen.add(node.pk)
        names += [_plain(node.name), _plain(node.legal_entity_name)]
        node = node.parent_company
    return seen, [name for name in names if name]


def names_another_company(company, text, addresses, known) -> bool:
    """Whether the mail names a company in the CRM other than this one or its group, or an address of one.

    ``addresses`` are those it was sent from and to."""
    ids, own = _group_of(company)
    for domain in {found.lower() for found in _ADDRESS_IN_TEXT.findall(' '.join([text, *addresses]))}:
        owners = {pk for listed, pks in known.domains.items() if domain_in(domain, (listed,)) for pk in pks}
        if owners and not owners & ids:
            return True
    written = normalise_for_quote(text)
    text = _plain(text)
    others = []
    for name, pk, strict in known.names:
        name = name.casefold()
        if pk in ids or name not in text:
            continue
        # Part of our own name, so it says nothing about somebody else ("Riverside" at "Riverside Hotel").
        if any(_says_name(name, mine) for mine in own):
            continue
        others.append((name, strict))
    # A longer name that holds ours ("... Hotel Beach") is another company, so it is looked for first.
    if any(_says_name(name, text) for name, _ in others if any(mine in name for mine in own)):
        return True
    for mine in sorted(own, key=len, reverse=True):
        text = text.replace(mine, ' \n ')
    return any(_says_name(name, text) and (not strict or _written_as_a_name(name, written)) for name, strict in others)


def _written_as_a_name(name, written) -> bool:
    """A short name counts only with a capital letter: "Zuma" and "ZUMA", not "zuma"."""
    return any(found[0][0].isupper() or bool(_THAI.match(found[0]))
               for found in re.finditer(rf'(?<!\w){re.escape(name)}(?!\w)', written, re.IGNORECASE))


def _never(message, copies, addresses, rules) -> str:
    """Why nobody but the mailbox's owner should see this message, or ''."""
    if any(copy.mailbox.email in rules.never for copy in copies):
        return 'never_mailbox'
    usable = False
    for copy in copies:
        labels, stored = set(copy.label_ids or ()), copy.mailbox.enforced_label_ids or {}
        if labels & (set(stored.get('private') or ()) | set(stored.get('headers_only') or ())):
            return 'private_label'
        if message_rule_action(addresses, rules.capture, copy.mailbox_id):
            return 'never_rule'
        usable = usable or (copy.mailbox.email in rules.allowed and copy.mailbox.enabled
                            and copy.mailbox.body_mode == 'body' and not labels & SKIP_SYSTEM_LABELS)
    if message.headers_only_rule:
        return 'never_rule'
    return '' if usable else 'mailbox_not_allowed'


def _is_mailing(subject, body) -> bool:
    """Whether the text looks like a newsletter. Never when it names a service or speaks of cancelling."""
    whole = f'{subject}\n{body}'
    if _NAMES_THE_SERVICE.search(whole) or _CANCELS.search(whole):
        return False
    if _NEWSLETTER.search(body):
        return True
    last = _LAST_WORD.search(body)
    above = body[:last.start()].splitlines() if last else []
    return any(_WORD.search(line) and not _SALUTATION.match(line) for line in above)


def _confidential_or_automated(message, addresses, subject, body) -> str:
    domains, own_addresses = capture_conf.internal_domains(), capture_conf.internal_addresses()
    if not any(not is_internal(item, domains, own_addresses) for item in addresses):
        return 'internal'
    if message.email_log_id:
        return 'sent_by_crm'
    if _CONFIDENTIAL_SUBJECT.search(subject) or _CONFIDENTIAL_BODY.search(body):
        return 'confidential'
    if _RESIGNS.search(body) and not _NAMES_THE_SERVICE.search(f'{subject}\n{body}'):
        return 'confidential'
    if _AUTOMATED_SUBJECT.search(subject):
        return 'automated'
    if message.direction == 'inbound' and (_AUTOMATED_SENDER.search(message.from_address.partition('@')[0])
                                           or _is_mailing(subject, body)):
        return 'automated'
    return ''


def matched_company(message):
    """(company, '') when capture or a person settled on exactly one, else (None, reason)."""
    conversation = message.conversation
    if conversation.is_mixed or conversation.link_state == 'ambiguous':
        return None, 'several_companies'
    by_status = {}
    for match in [*message.matches.all(), *conversation.matches.all()]:
        if match.target_type == 'company':
            by_status.setdefault(match.status, set()).add(str(match.target_id))
    settled = by_status.get('auto', set()) | by_status.get('confirmed', set())
    if conversation.company_id:
        settled.add(str(conversation.company_id))
    if not settled:
        return None, 'no_company'
    if len(settled) > 1:
        return None, 'several_companies'
    if by_status.get('proposed', set()) - settled or by_status.get('rejected', set()) & settled:
        return None, 'company_not_certain'
    company = Company.objects.select_related('parent_company').filter(pk=settled.pop()).first()
    if company is None:
        return None, 'no_company'
    people = {row.contact.company_id for row in message.participants.all() if row.contact is not None}
    return (None, 'several_companies') if people - {company.pk} else (company, '')


def is_domain_of(address, company) -> bool:
    """Whether the address is at a domain that only this company's people use, as far as the CRM knows."""
    domain = match_key(address).rpartition('@')[2]
    if not domain or is_freemail(domain):
        return False
    known = {email.lower().rpartition('@')[2]
             for email in Contact.objects.filter(company=company).values_list('email', flat=True)} - {''}
    listed = CompanyDomain.objects.filter(company=company, shared_group_domain=False).values_list('domain', flat=True)
    return domain_in(domain, [*listed, *known])


def is_known_sender(message, company) -> bool:
    """Whether the sender belongs to the company as far as the CRM knows."""
    key = match_key(message.from_address)
    known = {match_key(email) for email in Contact.objects.filter(company=company).values_list('email', flat=True)} - {''}
    return key in known or is_domain_of(message.from_address, company)


_SUBJECT_CODES = {'renewal': 'contract', 'finance': 'money', 'sales': 'money'}
_NO_TEXT = {'several_companies': 'no_text_several', 'company_not_certain': 'no_text_not_certain'}


def subject_code(subject, sender='') -> str:
    """'contract' or 'money' when a subject alone says so. '' otherwise, and always for private or automatic mail."""
    subject = ' '.join(visible(subject).split())
    if (_CONFIDENTIAL_SUBJECT.search(subject) or _AUTOMATED_SUBJECT.search(subject)
            or _AUTOMATED_SENDER.search(sender.partition('@')[0])):
        return ''
    return _SUBJECT_CODES.get(case_topic_for(subject), '')


# No letter: calendar entries, business cards, signatures of the mail itself, and pictures that belong to a signature.
_NO_LETTER = re.compile(r'\.(?:ics|vcf|p7s|asc|sig)$|^winmail\.dat$', re.IGNORECASE)
_NO_LETTER_TYPES = ('text/calendar', 'text/vcard', 'text/x-vcard', 'application/ics', 'application/ms-tnef')
_LOGO = re.compile(r'^image\d{3}\b|logo|signature|banner|icon', re.IGNORECASE)
_PHOTO = 100_000  # bytes; a smaller picture is taken for part of a signature
_SPEAKS_OF_IT = re.compile(r'\b(?:attach\w*|enclos\w*|anbei|anhang|angehängt\w*|beigefügt\w*)\b|แนบ', re.IGNORECASE)
_SHORT = 300  # characters above the greeting


def _is_letter(attachment) -> bool:
    """Whether it can hold what the sender wants to say, from its name, type and size. Capture leaves out inline images."""
    name, kind = str(attachment.get('filename') or ''), str(attachment.get('mime_type') or '').lower()
    if kind.startswith('image/'):
        return (attachment.get('size') or 0) >= _PHOTO and not _LOGO.search(name)
    return not (kind in _NO_LETTER_TYPES or kind.endswith('-signature') or _NO_LETTER.search(name))


def attachment_code(message, body) -> str:
    """The reason code for a customer's mail that may say in an attachment what its text does not, or ''."""
    letters = [one for one in message.attachments or () if isinstance(one, dict) and _is_letter(one)]
    if message.direction != 'inbound' or not letters:
        return ''
    names = [re.sub(r'[\W_]+', ' ', str(one.get('filename') or '').rpartition('.')[0] or str(one.get('filename') or ''))
             for one in letters]
    about = {_SUBJECT_CODES.get(case_topic_for(name)) for name in names}
    if 'contract' in about:
        return 'attachment_contract'
    if len(above_greeting(body)) > _SHORT and not _SPEAKS_OF_IT.search(body):
        return ''
    return 'attachment_money' if 'money' in about else 'attachment'


def _without_text(message, subject) -> Screened:
    """An empty mail, one with only an attachment, or one whose text capture did not store: a person has to look."""
    if message.direction == 'outbound':  # our own
        return Screened(SKIPPED, 'no_text')
    about = subject_code(subject)
    if about:
        return Screened(FOR_PERSON, f'no_text_{about}')
    company, reason = matched_company(message)
    if company is not None:
        return Screened(FOR_PERSON, 'no_text')
    if reason != 'no_company':
        return Screened(FOR_PERSON, _NO_TEXT[reason])
    if any(row.role == 'from' and row.contact is not None for row in message.participants.all()):
        return Screened(FOR_PERSON, 'no_text')
    # It can be private or spam, so the summary counts it and does not list it.
    return Screened(FOR_PERSON, 'no_text_no_company')


def screen(message, rules: Rules) -> Screened:
    """``message`` comes with copies, participants, matches and conversation; see runner.candidates."""
    copies = list(message.copies.all())
    addresses = [Address(row.address, row.display_name, row.domain, True) for row in message.participants.all()]
    subject, body = visible(message.subject).replace('\n', ' ').strip(), visible(message.body_text).strip()
    reason = _never(message, copies, addresses, rules) or _confidential_or_automated(message, addresses, subject, body)
    if reason:
        return Screened(SKIPPED, reason)
    if not body and message.text_expired:  # it had text, so nothing here may say that it had none
        return Screened(FOR_PERSON, 'text_expired')
    if not body:
        return _without_text(message, subject)
    if message.direction == 'claimed_internal':
        return Screened(FOR_PERSON, 'sender_not_certain')
    if message.message_id_synthetic or gmail_ref_problem(canonical_message_id(message.rfc_message_id)):
        return Screened(FOR_PERSON, 'no_message_id')
    company, reason = matched_company(message)
    if company is None:
        return Screened(FOR_PERSON, reason)
    if message.direction == 'inbound' and (_FORWARD_SUBJECT.search(subject) or _FORWARD_BODY.search(body)):
        return Screened(FOR_PERSON, 'forwarded')  # somebody else's words, perhaps about somebody else
    if names_another_company(company, f'{subject}\n{body}', [item.address for item in addresses], rules.known):
        return Screened(FOR_PERSON, 'several_companies')
    sender = ''
    if message.direction == 'inbound':
        name = ' '.join(visible(message.from_name).split())
        sender = f'{name} <{message.from_address}>' if name else message.from_address
    if len(body) > BODY_MAX:
        return Screened(FOR_PERSON, 'too_long')
    text = blank('\n'.join([*([f'From: {sender}'] if sender else []), f'Subject: {subject}', '', blank_under(subject, body)]))
    if len(text) > BODY_MAX:
        return Screened(FOR_PERSON, 'too_long')
    known = message.direction == 'outbound' or is_known_sender(message, company)
    proven = message.direction == 'outbound' or sender_is_proven(message.from_address, message.dkim_pass_domains)
    return Screened(READ, '', company, known, proven, text, (sender, subject, body))
