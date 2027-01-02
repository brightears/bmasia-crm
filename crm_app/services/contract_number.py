"""The real contract number before a contract is emailed.

A Draft carries a temporary number (DRAFT-0001). Contract.save() gives the real one (HK-CT27001,
TH-CT27001) when the contract becomes Sent, which is after the email has gone out. Sending from the
CRM therefore reserves it first, so the PDF, the subject and the text all carry it.
"""
import re

from django.utils import timezone


def is_temporary(number):
    return not number or number.startswith(('DRAFT-', 'C-'))


def give_final_number(contract, user=None):
    """(The contract with its real number, None), or (the contract, why it has none and is not sent).

    Call inside a transaction: the row stays locked.
    Only the number changes: status, dates and signals are left to the send itself.
    """
    from crm_app.models import AuditLog, Contract
    from crm_app.services.rene_phase2 import RenePhase2Error, _reserve_final_contract_number

    contract = Contract.objects.select_for_update(of=('self',)).select_related('company').get(pk=contract.pk)
    previous = contract.contract_number
    if contract.status not in ('Draft', 'Sent'):
        if not previous or previous.startswith('DRAFT-'):
            return contract, (
                f'This {contract.status.lower()} contract only has the temporary number {previous or "(none)"}, '
                'so it was not sent. A real number is given to a Draft when it is sent.')
        return contract, None
    if not is_temporary(previous):
        return contract, None
    try:
        number = _reserve_final_contract_number(contract)
    except RenePhase2Error:
        return contract, (
            f'No real contract number could be given to {previous or "this contract"}, so it was not sent. '
            'Check the billing entity of the contract and its company.')
    Contract.objects.filter(pk=contract.pk).update(contract_number=number, updated_at=timezone.now())
    contract.contract_number = number
    AuditLog.objects.create(
        user=user if user is not None and user.is_authenticated else None,
        action='UPDATE', model_name='Contract', record_id=str(contract.pk),
        changes={'contract_number': {'old': previous, 'new': number}, 'action': 'Number given before sending'})
    return contract, None


def with_final_number(text, temporary, number):
    """The prepared subject or text with the temporary number replaced by the real one."""
    if not text or not is_temporary(temporary):
        return text
    temporaries = [r'DRAFT-\d+'] + ([re.escape(temporary)] if temporary else [])
    return re.sub(rf'(?<!\w)(?:{"|".join(temporaries)})(?!\w)', number, text)
