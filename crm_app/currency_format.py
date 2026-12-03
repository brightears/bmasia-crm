"""How an amount's currency is written in front of the number.

US dollars keep the "$" sign the older documents have always printed. Every other
currency is written as its code and a space, the house style: "THB 108,000.00",
"SGD 5,000.00". A code not listed here is written the same way, so a new currency
never falls back to "$".
"""

CURRENCY_PREFIXES = {
    'USD': '$',
    'THB': 'THB ',
    'EUR': 'EUR ',
    'GBP': 'GBP ',
    'SGD': 'SGD ',
}


def currency_prefix(currency):
    """The text written before an amount in this currency, e.g. '$' or 'SGD '."""
    code = (currency or 'USD').strip().upper()
    return CURRENCY_PREFIXES.get(code, f'{code} ')


def format_amount(currency, amount):
    """An amount with its currency, two decimals: '$5,000.00', 'SGD 5,000.00'."""
    return f'{currency_prefix(currency)}{amount:,.2f}'
