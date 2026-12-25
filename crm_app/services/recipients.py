"""Who receives a customer email when the sender did not name the recipients.

One rule for every sender: a contact is chosen only when it is active, has an
email address and has the email setting for that kind of email switched on.
Automated emails (reminders, check-ins, follow-ups, prospecting) also need the
contact's master switch on and the contact not unsubscribed. Each sender may
prefer some contacts (for example the billing contact). A company that has such
a contact sends to it or to nobody: the settings only ever take people off the
list, they never move an email to someone else. The other contacts are the
default only when the company has no preferred contact at all. When nobody is
left the sender reports it and sends nothing, and the person chooses.

Recipients a person chose in the send dialog are not filtered here.
"""
import logging

logger = logging.getLogger(__name__)

# Kind of email -> the contact setting that must be on.
KIND_FLAGS = {
    'quote': 'receives_quote_emails',
    'contract': 'receives_contract_emails',
    'invoice': 'receives_invoice_emails',
    'receipt': 'receives_invoice_emails',
    'renewal': 'receives_renewal_emails',
    'payment': 'receives_payment_emails',
    'quarterly': 'receives_quarterly_emails',
    'seasonal': 'receives_seasonal_emails',
    'zone_alert': 'receives_soundtrack_alerts',
    'prospect': None,
}
AUTOMATED = frozenset({'renewal', 'payment', 'quarterly', 'seasonal', 'zone_alert', 'prospect', 'followup'})
LABELS = {
    'quote': 'quote', 'contract': 'contract', 'invoice': 'invoice', 'receipt': 'receipt (invoice)',
    'renewal': 'renewal', 'payment': 'payment', 'quarterly': 'quarterly', 'seasonal': 'seasonal',
    'zone_alert': 'zone alert', 'prospect': 'automated',
}


def eligible_contacts(contacts, kind, automated=None):
    """The contacts in ``contacts`` (a queryset) that may receive this kind of email."""
    flag = KIND_FLAGS[kind]
    queryset = contacts.filter(is_active=True, email__isnull=False).exclude(email='')
    if flag:
        queryset = queryset.filter(**{flag: True})
    is_automated = (kind in AUTOMATED) if automated is None else automated
    if is_automated:
        queryset = queryset.filter(receives_notifications=True, unsubscribed=False)
    return queryset


def _wants(contact, notification_type):
    """Whether the contact's list names this type. Anything stored that is not a list names none."""
    types = contact.notification_types
    return isinstance(types, list) and notification_type in types


def _preferred(contacts, prefer):
    """The active contacts ``prefer`` picks, whatever their email settings (or a blank address)."""
    return [c for c in contacts.filter(is_active=True, email__isnull=False) if prefer(c)]


def preferred_or_all(contacts, kind, prefer, automated=None):
    """Emails of the preferred contacts that may receive this kind of email.

    Everyone eligible only when the company has no preferred contact. A preferred
    contact whose setting is off is not replaced by another contact.
    """
    eligible = list(eligible_contacts(contacts, kind, automated))
    chosen = [c for c in eligible if prefer(c)] if _preferred(contacts, prefer) else eligible
    seen, emails = set(), []
    for contact in chosen:
        if contact.email not in seen:
            seen.add(contact.email)
            emails.append(contact.email)
    return emails


class NoRecipient(str):
    """A sender's message when no contact is set to receive this kind of email.

    A str, so a caller that shows or logs the message keeps working, that also
    carries the reply the API gives for it: 422 with
    {"code": "no_recipient", "kind", "company_id", "message", "error"}; "error"
    repeats the message for callers that read only that key. It is a business
    refusal, not a server error; screens match on the code, never on the text.
    """
    code = 'no_recipient'

    def __new__(cls, company, kind, message):
        value = super().__new__(cls, message)
        value.kind = kind
        value.company_id = str(company.pk)
        return value

    def body(self):
        return {'code': self.code, 'kind': self.kind, 'company_id': self.company_id,
                'message': str(self), 'error': str(self)}


def _is_billing(contact):
    return contact.contact_type == 'Billing' or _wants(contact, 'invoice')


def _decides_renewals(contact):
    return contact.contact_type in ('Primary', 'Decision Maker') or _wants(contact, 'renewal')


# Kind of email -> who the sender prefers, and how the refusal names them.
PREFERRED = {'invoice': (_is_billing, 'billing contact'),
             'renewal': (_decides_renewals, 'primary or decision-maker contact')}


def no_recipient_message(company, kind):
    """Why nobody was chosen: no email address, or the setting for this kind of email is off."""
    contacts = company.contacts.all()
    prefer, who = PREFERRED.get(kind, (None, 'contact'))
    considered = _preferred(contacts, prefer) if prefer else []
    if not considered:
        who, considered = 'contact', _preferred(contacts, lambda c: True)
    setting_on = [c for c in considered if getattr(c, KIND_FLAGS[kind])]
    label = LABELS.get(kind, kind)
    if considered and not any(c.email for c in considered):
        reason = f'No {who} of {company.name} has an email address.'
    elif setting_on and not any(c.email for c in setting_on):
        reason = f'No {who} of {company.name} with {label} emails switched on has an email address.'
    else:
        reason = f'No {who} of {company.name} is set to receive {label} emails.'
    return NoRecipient(company, kind, reason)


def no_recipient_response(message):
    """The API reply for a send that found nobody to send to, or None for any other outcome."""
    if not isinstance(message, NoRecipient):
        return None
    from rest_framework import status
    from rest_framework.response import Response

    return Response(message.body(), status=status.HTTP_422_UNPROCESSABLE_ENTITY)


# ------------------------------------------------------------------ per sender

def quote_recipients(company):
    return preferred_or_all(company.contacts.all(), 'quote', lambda c: True)


def contract_recipients(company):
    return preferred_or_all(company.contacts.all(), 'contract', lambda c: True)


def invoice_recipients(company):
    return preferred_or_all(company.contacts.all(), 'invoice', _is_billing)


def receipt_recipients(company):
    """The invoice setting decides; with it off for everyone, nobody."""
    return preferred_or_all(company.contacts.all(), 'receipt', lambda c: True)


def manual_renewal_recipients(company):
    return preferred_or_all(company.contacts.all(), 'renewal', _decides_renewals, automated=False)


def renewal_reminder_contacts(company):
    return [c for c in eligible_contacts(company.contacts.all(), 'renewal')
            if c.contact_type in ('Primary', 'Decision Maker') or _wants(c, 'renewal')]


def payment_reminder_contacts(company):
    return [c for c in eligible_contacts(company.contacts.all(), 'payment')
            if c.contact_type == 'Billing' or _wants(c, 'payment')]


def quarterly_checkin_contacts(company):
    return [c for c in eligible_contacts(company.contacts.all(), 'quarterly')
            if c.contact_type == 'Primary' or _wants(c, 'quarterly')]


def automated_stop_reason(contact):
    """Why an automated email no longer goes to this contact ('' when it still does), whatever its kind."""
    if not contact.is_active:
        return 'inactive'
    if contact.unsubscribed:
        return 'unsubscribed'
    return '' if contact.receives_notifications else 'email switched off'


CONTACT_STOPPED = 'Not sent: contact '  # starts the reason on a step skipped because of its contact


def contact_stopped_reply(contact):
    """The API reply when an automated email no longer goes to this contact, or None when it does."""
    reason = automated_stop_reason(contact)
    if not reason:
        return None
    from rest_framework import status
    from rest_framework.response import Response

    return Response({'code': 'contact_unavailable', 'error': f'{CONTACT_STOPPED}{reason}'},
                    status=status.HTTP_409_CONFLICT)


def _if_eligible(contact, kind):
    """``contact``, or None when it may not receive this kind of automated email. Never someone else."""
    if contact is None:
        return None
    return contact if eligible_contacts(type(contact).objects.filter(pk=contact.pk), kind, True).exists() else None


def followup_contact(company, kind):
    """The contact an automated quote or contract follow-up goes to when none is named.

    The first active contact (for a quote, the first still taking automated email),
    if its setting for this kind is on; else nobody.
    """
    pool = company.contacts.filter(is_active=True)
    if kind == 'quote':
        pool = pool.filter(receives_notifications=True, unsubscribed=False)
    else:
        pool = pool.filter(email__isnull=False)
    return _if_eligible(pool.first(), kind)


def prospect_contact(contacts, named=None):
    """The contact a prospect sequence is enrolled with, or None.

    The named contact (a quote's own) if active, else the active primary contact,
    else the first active contact with an email address; and only if that one still
    takes automated email. A contact that does not is never replaced by another;
    the log says who was skipped, by id.
    """
    if named is not None and named.is_active:
        chosen = named
    else:
        active = contacts.filter(is_active=True)
        chosen = (active.filter(is_primary=True).first()
                  or active.filter(email__isnull=False).exclude(email='').first())
    contact = _if_eligible(chosen, 'prospect')
    if chosen is not None and contact is None:
        reason = automated_stop_reason(chosen) if chosen.email else 'no email address'
        logger.info('Prospect enrolment skipped contact %s of company %s: %s',
                    chosen.pk, chosen.company_id, reason)
    return contact
