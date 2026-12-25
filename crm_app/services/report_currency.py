"""One currency per money report."""
from rest_framework.exceptions import ValidationError

REPORT_CURRENCIES = ('THB', 'USD', 'SGD')


def require_currency(currency):
    """The report's currency, or a refusal (HTTP 400): amounts in different currencies cannot be added."""
    if currency not in REPORT_CURRENCIES:
        raise ValidationError({'error': 'Choose one currency for this report: THB, USD or SGD.'})
    return currency
