"""Annex 1 price lists print the contract's own per-zone price.

Centara Thailand (template 18) printed "Cost/Zone/Year: THB 14,000.00" for
Soundtrack Your Brand in Annex 1 while the contract, in clause 2.7, charged
THB 12,000.00 per zone, so Cira held the PDF (Theo defect sd-68b370ab31211634).

In every contract template whose Annex 1 has the Centara price-list layout,
the two per-zone prices become tokens that print the contract's own price:

    <b>Option 1: Soundtrack Your Brand</b> ... Cost/Zone/Year: THB 14,000.00
        -> Cost/Zone/Year: {{soundtrack_price_per_zone|THB 14,000.00}}
    <b>Option 2: Licence Inclusive Music</b> ... Total Cost/Zone/Year: THB 12,000.00
        -> Total Cost/Zone/Year: {{beatbreeze_price_per_zone|THB 12,000.00}}

The old figure stays after "|" and prints only for a contract without that
service, so a price-list option the client did not take reads as before.
Nothing else in the template changes. Reversing restores the old figures.
"""

import re

from django.db import migrations


AMOUNT = r'(?:THB|USD|US\$)\s?[\d,]+\.\d{2}'
# Each pattern stays inside its own option: it may not cross the next
# "<b>Option" heading, so it can only change the price of that option.
PATTERNS = (
    (
        'soundtrack',
        re.compile(
            r'(<b>Option 1: Soundtrack Your Brand</b>(?:(?!<b>Option).)*?Cost/Zone/Year: )(' + AMOUNT + r')',
            re.DOTALL,
        ),
    ),
    (
        'beatbreeze',
        re.compile(
            r'(<b>Option 2: Licen[cs]e Inclusive Music</b>(?:(?!<b>Option).)*?Total Cost/Zone/Year: )(' + AMOUNT + r')',
            re.DOTALL,
        ),
    ),
)
TOKEN = re.compile(r'\{\{(soundtrack|beatbreeze)_price_per_zone\|([^{}]*)\}\}')


def price_tokens(content):
    for service, pattern in PATTERNS:
        content = pattern.sub(
            lambda match, service=service: f'{match.group(1)}{{{{{service}_price_per_zone|{match.group(2)}}}}}',
            content,
            count=1,
        )
    return content


def fixed_prices(content):
    return TOKEN.sub(lambda match: match.group(2), content)


def _apply(apps, change):
    ContractTemplate = apps.get_model('crm_app', 'ContractTemplate')
    for template in ContractTemplate.objects.order_by('id'):
        content = change(template.content or '')
        if content != template.content:
            print(f'  contract template {template.pk} ({template.name}): annex prices updated')
            template.content = content
            template.save(update_fields=['content', 'updated_at'])


def forwards(apps, schema_editor):
    _apply(apps, price_tokens)


def backwards(apps, schema_editor):
    _apply(apps, fixed_prices)


class Migration(migrations.Migration):

    dependencies = [
        ('crm_app', '0107_winback'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
