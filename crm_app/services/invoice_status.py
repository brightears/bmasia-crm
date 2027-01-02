"""The one rule for moving an invoice's status, used by every writer.

| From      | A plain update may set          | Sending the invoice              |
|-----------|---------------------------------|----------------------------------|
| Draft     | Sent, Overdue, Cancelled, Refunded | sets Sent                     |
| Sent      | Overdue, Cancelled, Refunded    | resend: status unchanged         |
| Overdue   | Sent, Cancelled, Refunded       | resend: status unchanged         |
| Paid      | Refunded                        | resend: status unchanged         |
| Cancelled | nothing                         | refused                          |
| Refunded  | nothing                         | refused                          |

- Paid is reached only through "Mark as paid" (crm_app/services/invoice_payments.py).
- Saving the current status is always allowed.
- Deliberate admin actions cover mistakes: "Mark selected invoices as unpaid" (Paid → Sent,
  keeps the receipt number) and "Reopen selected cancelled invoices" (Cancelled → Sent).

Writers: the invoice serializer (REST create/update, the agents' create_record/update_record,
bulk update_status), the send endpoint and EmailService.send_invoice_email, the payment
reminder sender (Sent → Overdue), and the Django admin change form.

The number: invoices are numbered in QuickBooks (for example HK260181). The invoice form fills in a
number of the CRM's own so that a Draft can be saved; it is temporary, and an invoice that still
carries one is never emailed (number_refusal). The form recognises the same numbers
(bmasia-crm-frontend/src/utils/invoiceNumber.ts).
"""
import re

PLAIN_UPDATE_MOVES = {
    'Draft': frozenset({'Sent', 'Overdue', 'Cancelled', 'Refunded'}),
    'Sent': frozenset({'Overdue', 'Cancelled', 'Refunded'}),
    'Overdue': frozenset({'Sent', 'Cancelled', 'Refunded'}),
    'Paid': frozenset({'Refunded'}),
    'Cancelled': frozenset(),
    'Refunded': frozenset(),
}

SENDABLE = frozenset({'Draft', 'Sent', 'Overdue', 'Paid'})


def plain_update_refusal(current, target):
    """None when an edit may move the invoice from ``current`` to ``target``, else the reason."""
    if target is None or current is None or target == current:
        return None
    if target == 'Paid':
        return ('An invoice is marked paid only with "Mark as paid", which records the payment date and '
                'issues the receipt number. Payments are recorded by a person in the CRM (Invoices → '
                'Mark as paid; API: POST /api/v1/invoices/{id}/mark_paid/). An agent cannot set Paid: '
                'tell the person which invoice was paid and the payment date.')
    if target in PLAIN_UPDATE_MOVES.get(current, frozenset()):
        return None
    if current == 'Paid':
        return (f'A paid invoice cannot be set to {target} by an edit. Paid can change only to Refunded; '
                'to undo a payment recorded by mistake, use the admin action "Mark selected invoices as '
                'unpaid" (it keeps the receipt number).')
    if current == 'Cancelled':
        return ('A cancelled invoice stays cancelled. To reopen one cancelled by mistake, use the admin '
                'action "Reopen selected cancelled invoices".')
    if current == 'Refunded':
        return 'A refunded invoice stays refunded.'
    if target == 'Draft':
        return (f'An invoice that is {current} cannot go back to Draft. Use Cancelled for one that '
                'should not stand.')
    return f'An invoice cannot move from {current} to {target} by an edit.'


def send_refusal(current):
    """None when the invoice may be emailed to the customer, else the reason."""
    if current in SENDABLE:
        return None
    reason = f'A {current.lower()} invoice is not sent to the customer.'
    if current == 'Cancelled':
        reason += ' Reopen it first if it was cancelled by mistake (admin: "Reopen selected cancelled invoices").'
    return reason


# DRAFT-0001, INV-TH-2027-0001 (next-number and the form's fallback) and INV-20260212-264 (the old form).
TEMPORARY_NUMBER = re.compile(r'DRAFT\b.*|INV-(TH|HK)-\d{4}-\d+|INV-\d{8}-\d+', re.IGNORECASE)


def number_refusal(number):
    """None when the invoice carries a real number, else why it is not emailed to the customer."""
    number = (number or '').strip()
    if number and not TEMPORARY_NUMBER.fullmatch(number):
        return None
    return (f'{number or "The empty number"} is a temporary number of the CRM, so the invoice was not sent. Issue the '
            'invoice in QuickBooks, put the QuickBooks number in "Invoice Number" (Edit), then send it.')


class InvoiceNotCancellable(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.message, self.status = message, status


def cancel_invoice(pk):
    """Cancel a Draft, Sent or Overdue invoice. Returns (invoice, old_status).

    The row is locked, so a payment recorded at the same moment is never overwritten.
    """
    from django.db import transaction
    from crm_app.models import Invoice, RevenueRecognitionSchedule
    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().get(pk=pk)
        old_status = invoice.status
        if old_status == 'Cancelled':
            raise InvoiceNotCancellable('This invoice is already cancelled.', old_status)
        if 'Cancelled' not in PLAIN_UPDATE_MOVES.get(old_status, ()):
            raise InvoiceNotCancellable(f'A {old_status.lower()} invoice cannot be cancelled.', old_status)
        invoice.status = 'Cancelled'
        invoice.save(update_fields=['status', 'updated_at'])
        # Kept for the record, counted nowhere: no revenue from a cancelled invoice.
        RevenueRecognitionSchedule.objects.filter(invoice=invoice).update(status='cancelled')
    return invoice, old_status


def record_send(invoice):
    """After a successful send: a Draft becomes Sent, and only if it is still a Draft in the database.

    A conditional update, so a payment or cancellation recorded while the email was going out is
    kept. Returns the status the invoice has afterwards (also set on ``invoice``).
    """
    from django.utils import timezone
    target = status_after_send(invoice.status)
    if target != invoice.status:
        type(invoice).objects.filter(pk=invoice.pk, status=invoice.status).update(
            status=target, updated_at=timezone.now())
    invoice.refresh_from_db(fields=['status', 'updated_at'])
    return invoice.status


def status_after_send(current):
    """The status once the invoice has been emailed: Draft becomes Sent; a resend changes nothing."""
    return 'Sent' if current == 'Draft' else current
