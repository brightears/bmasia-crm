"""Tell a discount on the whole quote from a copy of the line discounts.

Quote.discount_amount is a discount on the whole quote, on top of the line discounts: the subtotal is
already net of those, and total = subtotal - discount_amount + tax. The website form used to send the
sum of the line discounts in it, next to a total that did not subtract it. Browser tabs opened before
that was fixed still do, and a few stored quotes look like that.
"""
from decimal import Decimal

CENT = Decimal('0.01')


def _copies_line_discounts(discount, tax, total, lines):
    """True when `discount` is the sum of the line discounts and `total` does not subtract it."""
    gross = sum((quantity * price for quantity, price, _ in lines), Decimal('0'))
    line_discounts = sum((quantity * price * percent / 100 for quantity, price, percent in lines), Decimal('0'))
    if discount <= 0 or line_discounts <= 0 or abs(discount - line_discounts) > CENT:
        return False
    undiscounted = gross - line_discounts + tax
    return abs(total - undiscounted) < abs(total - (undiscounted - discount))


def sends_copied_line_discounts(data, quote=None):
    """True when a website write of a quote with its lines would subtract the line discounts twice.

    `data` is the validated data. A discount it names is judged by the lines and total sent with it;
    otherwise the discount, lines and total already stored on `quote` are judged.
    """
    if data.get('line_items') is None:
        return False  # the totals are not recalculated
    if 'discount_amount' in data:
        if 'total_value' not in data:
            return False
        tax = data['tax_amount'] if 'tax_amount' in data else getattr(quote, 'tax_amount', Decimal('0'))
        lines = [(line.get('quantity', Decimal('1')), line['unit_price'],
                  line.get('discount_percentage', Decimal('0'))) for line in data['line_items']]
        return _copies_line_discounts(data['discount_amount'], tax, data['total_value'], lines)
    if quote is None:
        return False
    return _copies_line_discounts(
        quote.discount_amount, quote.tax_amount, quote.total_value,
        list(quote.line_items.values_list('quantity', 'unit_price', 'discount_percentage')))
