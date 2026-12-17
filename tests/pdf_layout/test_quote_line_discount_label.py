"""A discounted quote line prints its discount under the amount. Synthetic data only."""

from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pytest
from pypdf import PdfReader

from crm_app.commercial_pdf import entity_profile_for
from crm_app.quote_pdf_v2 import build_quote_pdf_v2
from scripts.preview_commercial_pdf_v2 import ROOT, RelatedList, format_address_multiline, format_duration, sample_quote

LOGO = ROOT / "crm_app/static/crm_app/images/bmasia_logo.png"
ENTITY = entity_profile_for("BMAsia Limited")


def _item(price, discount=None, *, product="Beat Breeze", description="Lobby", quantity="1", unit_value=None):
    quantity, price = Decimal(quantity), Decimal(price)
    item = SimpleNamespace(
        product_service=product, description=description, quantity=quantity, unit_price=price,
        unit_value=unit_value and Decimal(unit_value),
        line_total=quantity * price * (1 - Decimal(discount or "0") / 100),
    )
    if discount is not None:
        item.discount_percentage = Decimal(discount)
    return item


def _pages(items, quote_discount="0"):
    quote = sample_quote()
    quote.line_items = RelatedList(items)
    quote.subtotal = sum((item.line_total for item in items), Decimal("0"))
    quote.discount_amount = Decimal(quote_discount)
    quote.total_value = quote.subtotal - quote.discount_amount
    pdf = build_quote_pdf_v2(quote, ENTITY, str(LOGO), format_address_multiline, format_duration)
    return [" ".join((page.extract_text() or "").split()) for page in PdfReader(BytesIO(pdf)).pages]


def _text(*args, **kwargs):
    return " ".join(_pages(*args, **kwargs))


@pytest.mark.parametrize("stored, printed", [
    ("10.00", "10%"), ("12.50", "12.5%"), ("33.33", "33.33%"), ("0.50", "0.5%"), ("100.00", "100%"), ("5", "5%"),
])
def test_the_discount_is_printed_as_entered_under_the_amount(stored, printed):
    amount = Decimal("1000") * (1 - Decimal(stored) / 100)

    assert f"USD {amount:,.2f} {printed} discount" in _text([_item("1000.00", stored)])


def test_only_the_discounted_lines_are_labelled():
    text = _text([
        _item("1000.00", "10.00", description="Lobby"),
        _item("500.00", "0.00", description="Pool"),
        _item("200.00", "12.50", product="Soundtrack Player", description="Player", quantity="3"),
    ])

    assert "USD 900.00 10% discount" in text
    assert "USD 525.00 12.5% discount" in text
    assert text.count("% discount") == 2
    assert "Subtotal USD 1,925.00" in text  # 900 + 500 + 525


@pytest.mark.parametrize("items", [
    [("1000.00", {})],
    [("1000.00", {}), ("0.00", {"product": "Soundtrack Player", "unit_value": "250.00"})],
], ids=["no discount", "with a complimentary item"])
def test_a_line_without_a_discount_prints_as_before(items):
    with_zero = _text([_item(price, "0.00", **more) for price, more in items], quote_discount="50.00")
    without_field = _text([_item(price, **more) for price, more in items], quote_discount="50.00")

    assert with_zero == without_field
    assert "% discount" not in with_zero
    assert "Discount (5%) -USD 50.00" in with_zero


def test_a_complimentary_item_is_never_labelled():
    text = _text([
        _item("1000.00", "0.00"),
        _item("0.00", "10.00", product="Soundtrack Player", unit_value="250.00"),
    ])

    assert "% discount" not in text
    assert "Value USD 250.00" in text


def test_a_line_discount_and_a_whole_quote_discount_both_show():
    text = _text([_item("1000.00", "10.00")], quote_discount="50.00")

    assert "USD 900.00 10% discount" in text
    assert "Discount (5%) -USD 50.00" in text
    assert "USD 850.00" in text


def test_a_discounted_line_keeps_its_label_on_its_own_page():
    pages = _pages([
        _item("1000.00", "10.00", description=f"ROOM{number:02d} " + "detail " * 30) for number in range(1, 13)
    ])

    assert len(pages) > 2
    for page in pages:
        assert page.count("% discount") == page.count("ROOM")
    assert sum(page.count("% discount") for page in pages) == 12
