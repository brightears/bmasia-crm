"""Quotes, contracts and invoices can be in Singapore dollars (SGD).

Marina Bay Sands is invoiced in SGD and the CRM had no SGD, so last year's
quotation was made outside it. This adds SGD to the currency choices of
Contract, Invoice and Quote. Only the choices change: the column stays a
three-letter text field, no row is touched, and nothing is converted.
Reversing removes SGD from the choices again.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_app', '0108_annex_prices_from_contract'),
    ]

    operations = [
        migrations.AlterField(
            model_name='contract',
            name='currency',
            field=models.CharField(
                choices=[
                    ('USD', 'USD - US Dollar'),
                    ('THB', 'THB - Thai Baht'),
                    ('SGD', 'SGD - Singapore Dollar'),
                ],
                default='USD',
                max_length=3,
            ),
        ),
        migrations.AlterField(
            model_name='invoice',
            name='currency',
            field=models.CharField(
                choices=[
                    ('USD', 'USD - US Dollar'),
                    ('THB', 'THB - Thai Baht'),
                    ('SGD', 'SGD - Singapore Dollar'),
                ],
                default='USD',
                max_length=3,
            ),
        ),
        migrations.AlterField(
            model_name='quote',
            name='currency',
            field=models.CharField(
                choices=[
                    ('USD', 'USD - US Dollar'),
                    ('THB', 'THB - Thai Baht'),
                    ('EUR', 'EUR - Euro'),
                    ('GBP', 'GBP - British Pound'),
                    ('SGD', 'SGD - Singapore Dollar'),
                ],
                default='USD',
                max_length=3,
            ),
        ),
    ]
