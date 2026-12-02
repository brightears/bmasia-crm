"""Chinese and Japanese stored text prints in Noto Sans SC in customer PDFs.

DejaVu Sans has no Han or kana glyphs, so a Chinese legal name or address
printed as boxes while the text layer kept the right characters (Theo defect
sd-01473444eb702255, a Hilton HPA). CJK runs now switch to the bundled Noto
Sans SC Regular/Bold, the rest of the document stays in DejaVu, and the text
layer keeps the stored string.

The fonts are read from crm_app/fonts/. These tests fail when the files are
missing, on purpose. All names and addresses below are invented.
"""
from datetime import date
from decimal import Decimal
from io import BytesIO
import os
import re
from types import SimpleNamespace

import pytest
from pypdf import PdfReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, Table

from crm_app import pdf_cjk
from crm_app.commercial_pdf import BOLD_FONT, BODY_FONT, document_styles, entity_profile_for, html_text
from crm_app.models import Company, Contract, ContractLineItem
from crm_app.pdf_cjk import check_cjk_fonts, ensure_cjk_fonts
from crm_app.pdf_thai import ThaiAwareParagraph
from crm_app.tests import test_hilton_template_rendering as hilton


CJK_LEGAL_NAME = '广州示例酒店管理有限公司'
CJK_ADDRESS = '广州市示例区测试路 18 号'
TRAD_NAME = '香港示範酒店（灣仔）有限公司'
JAPANESE = 'テスト株式会社、東京都'
CJK_SIGNER = '李示例'
CJK_ZONE = '大堂 & 酒吧 <一楼>'
CJK_LONG_RUN = '示例国际酒店管理集团股份有限公司广州分公司测试部门名称很长'
THAI_NAME = 'บริษัท ทดสอบ จำกัด'

CJK_CHAR = re.compile(r'[　-ヿ㐀-鿿豈-﫿＀-￯]')
ALL_CJK_FIXTURES = [CJK_LEGAL_NAME, CJK_ADDRESS, TRAD_NAME, JAPANESE, CJK_SIGNER, CJK_ZONE, CJK_LONG_RUN]


def _flat(text):
    return ' '.join(text.split())


def _runs(pdf_bytes):
    """(page, font, text) for every text operation in the PDF."""
    runs = []
    for number, page in enumerate(PdfReader(BytesIO(pdf_bytes)).pages, start=1):
        def visit(text, _cm, _tm, font, _size, number=number):
            if text.strip() and font is not None:
                runs.append((number, str(font['/BaseFont']).split('+')[-1], text))
        page.extract_text(visitor_text=visit)
    return runs


def _text(pdf_bytes):
    return _flat(' '.join(page.extract_text() for page in PdfReader(BytesIO(pdf_bytes)).pages))


def _embedded_fonts(pdf_bytes):
    """{base font name: set of unicode code points its subset can draw}."""
    fonts = {}
    for page in PdfReader(BytesIO(pdf_bytes)).pages:
        for font in page['/Resources']['/Font'].values():
            font = font.get_object()
            name = str(font['/BaseFont']).split('+')[-1]
            fonts.setdefault(name, set())
            if '/ToUnicode' in font:
                cmap = font['/ToUnicode'].get_object().get_data().decode('latin-1')
                for hexes in re.findall(r'<([0-9A-Fa-f]{2,4})>\s*<([0-9A-Fa-f]{4,8})>', cmap):
                    fonts[name].add(int(hexes[1], 16))
    return fonts


def _assert_cjk_in_noto(pdf_bytes, *values):
    """Every CJK character is drawn by an embedded Noto Sans SC subset that has
    its glyph, and Latin text stays in DejaVu."""
    runs = _runs(pdf_bytes)
    cjk_runs = [(font, text) for _page, font, text in runs if CJK_CHAR.search(text)]
    assert cjk_runs, 'no CJK text was drawn'
    wrong = [(font, text) for font, text in cjk_runs if not font.startswith('NotoSansSC')]
    assert not wrong, wrong
    latin_fonts = {font for _page, font, text in runs if re.search(r'[A-Za-z]{3}', text)}
    assert latin_fonts <= {'DejaVuSans', 'DejaVuSans-Bold'}, latin_fonts
    # The glyphs themselves are embedded: each CJK character of each value is
    # mapped in a Noto subset's ToUnicode table (a box would map to nothing).
    embedded = set().union(*(codes for name, codes in _embedded_fonts(pdf_bytes).items()
                             if name.startswith('NotoSansSC')))
    for value in values:
        missing = sorted({char for char in value if CJK_CHAR.match(char) and ord(char) not in embedded})
        assert not missing, (value, missing)
    return runs


# --- font files and the startup guard ------------------------------------

def test_font_files_ship_with_the_code_and_cover_every_fixture_character():
    for font_name, path in pdf_cjk.CJK_FONT_FILES.items():
        assert os.path.isfile(path), f'{font_name} missing at {path}'
        face = TTFont(f'{font_name}-coverage', path).face
        missing = sorted({
            hex(ord(char)) for value in ALL_CJK_FIXTURES + [
                '广州天马酒店有限公司翡翠希尔顿酒店', '广州高新技术产业开发区广州科学城凝彩路',
            ] for char in value
            if CJK_CHAR.match(char) and ord(char) not in face.charToGlyph
        })
        assert not missing, (font_name, missing)
    assert check_cjk_fonts() == []


def test_font_files_are_regular_and_bold_weights_not_the_thin_default():
    import struct
    # usWeightClass is the uint16 at offset 4 of the OS/2 table.
    weights = {
        name: struct.unpack('>H', TTFont(f'{name}-weight', path).face.get_table('OS/2')[4:6])[0]
        for name, path in pdf_cjk.CJK_FONT_FILES.items()
    }
    assert weights == {pdf_cjk.CJK_FONT: 400, pdf_cjk.CJK_BOLD_FONT: 700}


def test_system_check_is_registered_and_reports_a_missing_font(monkeypatch, tmp_path):
    from django.core import checks
    assert check_cjk_fonts in checks.registry.registry.get_checks()

    monkeypatch.setattr(pdf_cjk, 'CJK_FONT_FILES', {
        pdf_cjk.CJK_FONT: str(tmp_path / 'NotoSansSC-Regular.ttf'),
        pdf_cjk.CJK_BOLD_FONT: str(tmp_path / 'NotoSansSC-Bold.ttf'),
    })
    assert [error.id for error in check_cjk_fonts()] == ['crm_app.E111', 'crm_app.E111']
    with pytest.raises(RuntimeError, match='CJK PDF font file missing'):
        ensure_cjk_fonts()
    with pytest.raises(RuntimeError, match='CJK PDF font file missing'):
        ThaiAwareParagraph(html_text(CJK_LEGAL_NAME), document_styles()['body'])


# --- paragraph mechanism ---------------------------------------------------

def _frag_view(paragraph):
    return [(frag.text, frag.fontName, frag.fontSize, getattr(frag, 'rise', 0)) for frag in paragraph.frags]


def test_paragraph_without_cjk_is_identical_to_a_plain_paragraph():
    styles = document_styles()
    for markup, style in [
        ('Harbour Light Hospitality Limited', styles['body']),
        ('<b>Billing:</b> Annual &amp; F&amp;B &lt;Ops&gt; Đà Nẵng ✓ — “quoted”', styles['body']),
        ('TOTAL', styles['body_bold']),
    ]:
        assert _frag_view(ThaiAwareParagraph(markup, style)) == _frag_view(Paragraph(markup, style))


def test_mixed_line_switches_font_per_run_and_keeps_escaped_text_exact():
    styles = document_styles()
    value = f'Example Hotel Co., Ltd. / {CJK_LEGAL_NAME}, {CJK_ADDRESS}, {CJK_ZONE}'
    paragraph = ThaiAwareParagraph(html_text(value), styles['body'])
    assert paragraph.getPlainText() == value
    for frag in paragraph.frags:
        if CJK_CHAR.search(frag.text):
            assert frag.fontName == pdf_cjk.CJK_FONT, frag.text
            assert not re.search(r'[A-Za-z0-9&<>]', frag.text), frag.text
        else:
            assert frag.fontName == BODY_FONT, frag.text
    # The house number between two CJK runs stays in DejaVu.
    assert any(frag.text.strip() == '18' and frag.fontName == BODY_FONT for frag in paragraph.frags)
    assert '& 酒吧 <' in ''.join(frag.text for frag in paragraph.frags)


def test_thai_and_cjk_in_one_paragraph_each_get_their_own_font():
    paragraph = ThaiAwareParagraph(html_text(f'{THAI_NAME} / {CJK_LEGAL_NAME}'), document_styles()['body'])
    fonts = {frag.text.strip(): frag.fontName.split('.')[0] for frag in paragraph.frags if frag.text.strip()}
    assert fonts[CJK_LEGAL_NAME] == pdf_cjk.CJK_FONT
    assert {font for text, font in fonts.items() if re.search('[฀-๿]', text)} == {'Sarabun'}


def test_traditional_chinese_and_japanese_use_the_cjk_font():
    paragraph = ThaiAwareParagraph(html_text(f'{TRAD_NAME} {JAPANESE}'), document_styles()['body'])
    assert {frag.fontName for frag in paragraph.frags if CJK_CHAR.search(frag.text)} == {pdf_cjk.CJK_FONT}
    assert paragraph.getPlainText() == f'{TRAD_NAME} {JAPANESE}'


def test_bold_text_uses_the_cjk_bold_face():
    styles = document_styles()
    paragraph = ThaiAwareParagraph(html_text(f'TOTAL {CJK_LEGAL_NAME}'), styles['body_bold'])
    assert {frag.fontName for frag in paragraph.frags if CJK_CHAR.search(frag.text)} == {pdf_cjk.CJK_BOLD_FONT}
    assert {frag.fontName for frag in paragraph.frags if 'TOTAL' in frag.text} == {BOLD_FONT}


def _wrapped_lines(paragraph, width):
    paragraph.wrap(width, 1000)
    lines = []
    for line in paragraph.blPara.lines:
        if paragraph.blPara.kind == 0:
            extra, words = line
            lines.append((' '.join(words), extra))
        else:
            lines.append((''.join(frag.text for frag in line.words), line.extraSpace))
    return lines


def test_long_cjk_run_wraps_inside_a_narrow_cell():
    style = document_styles()['body']
    value = f'{CJK_LONG_RUN} {CJK_ADDRESS}'
    paragraph = ThaiAwareParagraph(html_text(value), style)
    width = 120
    lines = _wrapped_lines(paragraph, width)
    assert len(lines) >= 3
    for text, extra in lines:
        assert extra >= -0.01, f'line wider than the cell: {text}'
    assert ''.join(text for text, _ in lines).replace(' ', '') == value.replace(' ', '')
    Table([[paragraph]], colWidths=[width + 18]).wrap(width + 18, 1000)


def test_width_is_measured_with_the_cjk_font():
    style = document_styles()['body']
    ensure_cjk_fonts()
    paragraph = ThaiAwareParagraph(html_text(CJK_LEGAL_NAME), style)
    [(_text, extra)] = _wrapped_lines(paragraph, 1000)
    expected = pdfmetrics.stringWidth(CJK_LEGAL_NAME, pdf_cjk.CJK_FONT, style.fontSize)
    assert 1000 - extra == pytest.approx(expected, abs=0.01)
    # A CJK character is a full em wide.
    assert expected == pytest.approx(len(CJK_LEGAL_NAME) * style.fontSize, rel=0.01)


# --- documents -------------------------------------------------------------

def test_hilton_hpa_prints_chinese_legal_name_and_address():
    """The defect's own path: a Hilton full template (template 19 renders here)
    with a Chinese legal name and address."""
    contract = hilton._contract(
        'This Hotel Participation Agreement is between {{hotel_legal_name}} '
        '(trading as {{hotel_trading_name}}), of {{client_address}}, and BMAsia Limited.<br/>'
        '<b>Hotel: {{hotel_legal_name}}</b><br/>{{service_product_managed_name}}<br/>{{zones_table}}'
    )
    contract.company.legal_entity_name = CJK_LEGAL_NAME
    contract.company.address_line1 = CJK_ADDRESS
    contract.company.city = '广州'
    view = hilton.ContractViewSet()
    view.request = SimpleNamespace(user=SimpleNamespace(is_authenticated=False))
    response = view._generate_principal_terms_pdf(contract)
    assert response.status_code == 200
    pdf = response.content
    text = _text(pdf)
    assert text.count(CJK_LEGAL_NAME) >= 2, text
    assert _flat(CJK_ADDRESS) in text
    # Inline <b> in a DejaVu paragraph resolves to the regular DejaVu face (no
    # DejaVu family is registered), so the CJK text next to it is regular too.
    _assert_cjk_in_noto(pdf, CJK_LEGAL_NAME, CJK_ADDRESS)


def _cjk_agreement():
    company = Company.objects.create(
        name='Example Garden Hotel', legal_entity_name=CJK_LEGAL_NAME, country='China',
        city='广州', address_line1=CJK_ADDRESS, billing_entity='BMAsia Limited',
    )
    agreement = Contract.objects.create(
        company=company, contract_number='HK-CT-CJK-TEST',
        contract_type='Annual', contract_category='standard', status='Draft',
        start_date=date(2026, 10, 1), end_date=date(2027, 9, 30),
        value=Decimal('1000.00'), total_value=Decimal('1000.00'), tax_rate=Decimal('0.00'),
        currency='USD', billing_frequency='Annual', property_name='Example Garden Hotel',
        customer_contact_name=CJK_SIGNER, customer_contact_title='Purchasing Manager',
        customer_contact_email='contact@example.com',
        bmasia_contact_name='Example Account Lead', bmasia_contact_title='Account Manager',
        bmasia_contact_email='lead@example.com',
        customer_signatory_name=CJK_SIGNER, customer_signatory_title='总经理',
        bmasia_signatory_name='Example Supplier Signer', bmasia_signatory_title='Director',
    )
    agreement.service_locations.create(location_name=CJK_ZONE, platform='beatbreeze', sort_order=0)
    ContractLineItem.objects.create(
        contract=agreement, product_service='Beat Breeze', quantity=Decimal('1'),
        unit_price=Decimal('1000.00'), line_total=Decimal('1000.00'),
    )
    return agreement


def _render_contract(agreement):
    from crm_app.views import ContractViewSet
    view = ContractViewSet()
    view.get_object = lambda: agreement
    view.request = SimpleNamespace(
        user=SimpleNamespace(is_authenticated=False), _bmasia_suppress_pdf_activity=True,
    )
    response = view.pdf(view.request, pk=agreement.pk)
    assert response.status_code == 200, getattr(response, 'data', None)
    return response.content


@pytest.mark.django_db
def test_standard_agreement_prints_cjk_in_every_slot():
    pdf = _render_contract(_cjk_agreement())
    text = _text(pdf)
    # Identity card, preamble and customer signature block.
    assert text.count(CJK_LEGAL_NAME) >= 3, text
    for value in (CJK_ADDRESS, CJK_SIGNER, '总经理', CJK_ZONE):
        assert _flat(value) in text, value
    _assert_cjk_in_noto(pdf, CJK_LEGAL_NAME, CJK_ADDRESS, CJK_SIGNER, CJK_ZONE)


def _commercial_fixtures():
    from scripts.preview_commercial_pdf_v2 import (
        ROOT, format_address_multiline, format_duration, sample_invoice, sample_quote,
    )
    return ROOT, format_address_multiline, format_duration, sample_invoice, sample_quote


def test_quote_prints_cjk_prepared_for_and_line_item():
    from crm_app.quote_pdf_v2 import build_quote_pdf_v2
    root, address, duration, _sample_invoice, sample_quote = _commercial_fixtures()
    quote = sample_quote()
    quote.company.legal_entity_name = CJK_LEGAL_NAME
    quote.company.address_line1 = CJK_ADDRESS
    quote.company.address_line2 = ''
    quote.contact.name = CJK_SIGNER
    quote.line_items.all()[0].description = f'{CJK_ZONE} {JAPANESE}'
    pdf = build_quote_pdf_v2(
        quote, entity_profile_for('BMAsia Limited'),
        str(root / 'crm_app/static/crm_app/images/bmasia_logo.png'), address, duration,
    )
    text = _text(pdf)
    for value in (CJK_LEGAL_NAME, CJK_ADDRESS, CJK_SIGNER, CJK_ZONE, JAPANESE):
        assert _flat(value) in text, value
    _assert_cjk_in_noto(pdf, CJK_LEGAL_NAME, CJK_ADDRESS, CJK_SIGNER, JAPANESE)


@pytest.mark.parametrize('is_receipt', [False, True])
def test_invoice_and_receipt_print_cjk_bill_to(is_receipt):
    from crm_app.invoice_pdf_v2 import build_invoice_pdf_v2
    root, address, _duration, sample_invoice, _sample_quote = _commercial_fixtures()
    invoice = sample_invoice()
    invoice.company.legal_entity_name = TRAD_NAME
    invoice.company.address_line1 = CJK_ADDRESS
    invoice.company.address_line2 = ''
    pdf = build_invoice_pdf_v2(
        invoice, entity_profile_for('BMAsia Limited'),
        str(root / 'crm_app/static/crm_app/images/bmasia_logo.png'), address, is_receipt=is_receipt,
    )
    text = _text(pdf)
    for value in (TRAD_NAME, CJK_ADDRESS):
        assert _flat(value) in text, value
    _assert_cjk_in_noto(pdf, TRAD_NAME, CJK_ADDRESS)


def test_document_without_cjk_embeds_no_cjk_font():
    from crm_app.quote_pdf_v2 import build_quote_pdf_v2
    root, address, duration, _sample_invoice, sample_quote = _commercial_fixtures()
    pdf = build_quote_pdf_v2(
        sample_quote(), entity_profile_for('BMAsia Limited'),
        str(root / 'crm_app/static/crm_app/images/bmasia_logo.png'), address, duration,
    )
    assert not any(name.startswith('NotoSansSC') for name in _embedded_fonts(pdf)), _embedded_fonts(pdf)
