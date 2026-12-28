"""Decides, without any model, whether a captured message may be read and which company it is about.

``skipped``     never sent to the model: private, internal, automated or confidential mail.
``for_person``  the company or the sender is not certain; nothing is created, a person looks.
``read``        exactly one company, from what capture and people have already matched.

The rules are asked again right before anything is stored, because a private label or a
never-rule can arrive while the model is reading.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from agent_inbox.message_ids import canonical_message_id, gmail_ref_problem
from agent_inbox.models import BODY_MAX
from agent_inbox.validation import normalise_for_quote
from crm_app.models import Company, Contact
from mail_capture import conf as capture_conf
from mail_capture.credentials import never_mailboxes
from mail_capture.models import CompanyDomain
from mail_capture.parse import Address, domain_in, is_internal, match_key
from mail_capture.rules import SKIP_SYSTEM_LABELS, is_freemail, message_rule_action
from mail_capture.snapshot import load_rules
from mail_to_crm.blanking import blank, visible

READ, SKIPPED, FOR_PERSON = 'read', 'skipped', 'for_person'

_AUTOMATED_SENDER = re.compile(
    r'^(?:no|not|do[._-]?not)[._-]?reply|noreply|^(?:mailer-daemon|postmaster|bounces?|notifications?|notify|alerts?'
    r'|newsletters?|news|marketing|mailing|campaigns?|updates?|automailer|auto-?confirm|system)(?:[+._-]|$)', re.IGNORECASE)
_AUTOMATED_SUBJECT = re.compile(
    r'^\s*(?:auto(?:matic)?[ -]?(?:reply|response|antwort)|out of (?:the )?office|undeliver(?:able|ed)|delivery status|mail delivery'
    r'|returned mail|failure notice|(?:accepted|declined|tentative|invitation|updated invitation|cancell?ed event)\s*:'
    r'|read:|ตอบกลับอัตโนมัติ)', re.IGNORECASE)
_NEWSLETTER = re.compile(  # the footer of a mailing; not a client who wants to "unsubscribe from the service"
    r'\bunsubscribe\b[^\n]{0,30}(?:\bhere\b|\blink\b|https?:|from (?:this|these|future) )|(?:click|tap|link)[^\n]{0,60}\bunsubscribe\b'
    r'|^\W*unsubscribe\W*$|\bto unsubscribe\b[ ,:]*(?:please )?(?:click|reply|visit|follow)'
    r'|\bopt[ -]out (?:of|from) (?:this|these|future|receiving)|view (?:this (?:email|message) )?in (?:your |a )?browser'
    r'|manage (?:your )?(?:email )?preferences|ยกเลิกการรับข่าวสาร', re.IGNORECASE | re.MULTILINE)
_CONFIDENTIAL_SUBJECT = re.compile(
    r'\b(?:salar(?:y|ies)|payroll|pay ?slips?|wages?|bonus(?:es)?|(?-i:HR)|human resources|employment (?:contract|agreement|offer)'
    r'|resignation|severance|termination of employment|disciplinary|performance review|(?:sick|annual|maternity) leave'
    r'|leave request|medical certificate|job application|curriculum vitae|recruitment|work permit'
    r'|shareholders?|dividends?|company valuation|exit (?:share|package)|sale of the company|share transfer'
    r'|bank statements?|online banking|e-?banking|bank loan|credit facility'
    r'|password|passcode|(?:verification|security|login|access|one[- ]time) codes?|otp)\b'
    r'|เงินเดือน|สลิปเงินเดือน|ลาออก|สัญญาจ้าง|ใบลา|ผู้ถือหุ้น|เงินปันผล|รหัสผ่าน|ใบอนุญาตทำงาน', re.IGNORECASE)
_CONFIDENTIAL_BODY = re.compile(
    r'\b(?:(?:my|your|his|her|their|net|gross|base|monthly) salar(?:y|ies)|salary (?:increase|review|payment|slip)|payroll|pay ?slips?'
    r'|employment (?:contract|agreement)|letter of resignation|severance pay|disciplinary (?:action|hearing)'
    r'|shareholders? (?:agreement|meeting|loan)|exit (?:share|package)|sale of the company)\b'
    r'|เงินเดือน|สลิปเงินเดือน|หนังสือลาออก|ผู้ถือหุ้น|เงินปันผล', re.IGNORECASE)
_WORD = re.compile(r'\w')


@dataclass(frozen=True)
class Rules:
    """What the screening compares a message with; read once per run and once more per message stored."""
    capture: tuple
    never: frozenset
    allowed: frozenset
    names: tuple = ()  # (name, company id) of every company whose name is telling enough


@dataclass(frozen=True)
class Screened:
    status: str
    reason: str = ''
    company: Company | None = None
    known_sender: bool = False
    text: str = ''             # what the model reads and what is stored: secrets blanked
    parts: tuple = ()          # the original sender line, subject and body, to check quotes against


def current_rules(names=None) -> Rules:
    from mail_to_crm import conf
    return Rules(load_rules(), frozenset(never_mailboxes()), conf.mailboxes(), company_names() if names is None else names)


def _plain(text) -> str:
    return normalise_for_quote(text).casefold()


def company_names() -> tuple:
    """Names of two words or more. Our own (they stand in our signature) are left out."""
    ours = {label.split()[0].casefold() for label, _ in Company._meta.get_field('billing_entity').choices or ()}
    rows = []
    for pk, name in Company.objects.values_list('pk', 'name'):
        name = _plain(name)
        if len(name) >= 8 and ' ' in name and name.split()[0] not in ours:
            rows.append((name, pk))
    return tuple(rows)


def _says_name(name, text) -> bool:
    at = text.find(name)
    while at >= 0:
        end = at + len(name)
        if not (at and _WORD.match(text[at - 1])) and not (end < len(text) and _WORD.match(text[end])):
            return True
        at = text.find(name, at + 1)
    return False


def names_another_company(company, text, names) -> bool:
    """Whether the mail names a company in the CRM other than this one or its group."""
    text = _plain(text)
    own, node, seen = [], company, set()
    while node is not None and node.pk not in seen:
        seen.add(node.pk)
        own += [_plain(node.name), _plain(node.legal_entity_name)]
        node = node.parent_company
    others = [name for name, pk in names if pk not in seen and name in text]
    # A longer name that holds ours ("... Hotel Beach") is another company, so it is looked for first.
    if any(_says_name(name, text) for name in others if any(mine and mine in name for mine in own)):
        return True
    for mine in sorted(filter(None, own), key=len, reverse=True):
        text = text.replace(mine, ' \n ')
    return any(_says_name(name, text) for name in others)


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


def _confidential_or_automated(message, addresses, subject, body) -> str:
    domains, own_addresses = capture_conf.internal_domains(), capture_conf.internal_addresses()
    if not any(not is_internal(item, domains, own_addresses) for item in addresses):
        return 'internal'
    if message.email_log_id:
        return 'sent_by_crm'
    if _CONFIDENTIAL_SUBJECT.search(subject) or _CONFIDENTIAL_BODY.search(body):
        return 'confidential'
    if _AUTOMATED_SUBJECT.search(subject):
        return 'automated'
    if message.direction == 'inbound' and (_AUTOMATED_SENDER.search(message.from_address.partition('@')[0])
                                           or _NEWSLETTER.search(body)):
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


def is_known_sender(message, company) -> bool:
    """Whether the sender belongs to the company as far as the CRM knows."""
    key = match_key(message.from_address)
    domain = key.rpartition('@')[2]
    if not domain:
        return False
    known = {match_key(email) for email in Contact.objects.filter(company=company).values_list('email', flat=True)}
    if key in known:
        return True
    if is_freemail(domain):
        return False
    listed = CompanyDomain.objects.filter(company=company, shared_group_domain=False).values_list('domain', flat=True)
    return domain_in(domain, [*listed, *{address.rpartition('@')[2] for address in known} - {''}])


def screen(message, rules: Rules) -> Screened:
    """``message`` comes with copies, participants, matches and conversation; see runner.candidates."""
    copies = list(message.copies.all())
    addresses = [Address(row.address, row.display_name, row.domain, True) for row in message.participants.all()]
    subject, body = visible(message.subject).replace('\n', ' ').strip(), visible(message.body_text).strip()
    reason = _never(message, copies, addresses, rules) or _confidential_or_automated(message, addresses, subject, body)
    if reason:
        return Screened(SKIPPED, reason)
    if not body:
        return Screened(SKIPPED, 'no_text')
    if message.direction == 'claimed_internal':
        return Screened(FOR_PERSON, 'sender_not_certain')
    if message.message_id_synthetic or gmail_ref_problem(canonical_message_id(message.rfc_message_id)):
        return Screened(FOR_PERSON, 'no_message_id')
    company, reason = matched_company(message)
    if company is None:
        return Screened(FOR_PERSON, reason)
    if names_another_company(company, f'{subject}\n{body}', rules.names):
        return Screened(FOR_PERSON, 'several_companies')
    sender = ''
    if message.direction == 'inbound':
        name = ' '.join(visible(message.from_name).split())
        sender = f'{name} <{message.from_address}>' if name else message.from_address
    text = blank('\n'.join([*([f'From: {sender}'] if sender else []), f'Subject: {subject}', '', body]))
    if len(text) > BODY_MAX:
        return Screened(FOR_PERSON, 'too_long')
    known = message.direction == 'outbound' or is_known_sender(message, company)
    return Screened(READ, '', company, known, text, (sender, subject, body))
