"""What the sales overview needs to know about a deal, and a read-only role for the owners.

Opportunity: the product can be "Undecided" (the customer is looking at both; blank still
means nobody recorded it) and the source can be "Self sign-up". New fields: kind of deal,
market, zones, currency, whether the deal is with a reseller or partner, which partner
brought it, why it was lost, which deal it duplicates, and the next step. All new fields start empty: no row's
meaning changes and nothing is filled in here. Columns that cannot be NULL have a default in
the database, so the previous version can still add deals during a deploy and after a rollback.

User: the role "Owner" reads and changes nothing. No account gets it from this migration.
Reversing drops the new columns with whatever was recorded in them.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_app', '0109_sgd_currency'),
    ]

    operations = [
        migrations.AlterField(
            model_name='user',
            name='role',
            field=models.CharField(
                choices=[
                    ('Sales', 'Sales'),
                    ('Finance', 'Finance'),
                    ('Tech', 'Tech Support'),
                    ('Music', 'Music Design'),
                    ('Admin', 'Admin'),
                    ('Owner', 'Owner (read only)'),
                ],
                default='Sales',
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name='opportunity',
            name='service_type',
            field=models.CharField(
                blank=True,
                choices=[('soundtrack', 'Soundtrack'), ('beatbreeze', 'Beat Breeze'), ('undecided', 'Undecided')],
                help_text='Primary service/product for this opportunity',
                max_length=20,
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name='opportunity',
            name='lead_source',
            field=models.CharField(
                blank=True,
                choices=[
                    ('Website', 'Website'),
                    ('Website Inquiry', 'Website Inquiry'),
                    ('Referral', 'Referral'),
                    ('Cold Call', 'Cold Call'),
                    ('Email Campaign', 'Email Campaign'),
                    ('Social Media', 'Social Media'),
                    ('Trade Show', 'Trade Show'),
                    ('Partner', 'Partner'),
                    ('Direct Mail', 'Direct Mail'),
                    ('Webinar', 'Webinar'),
                    ('AI Research', 'AI Research'),
                    ('Self sign-up', 'Self sign-up'),
                    ('Other', 'Other'),
                ],
                max_length=50,
            ),
        ),
        migrations.AddField(
            model_name='opportunity',
            name='deal_kind',
            field=models.CharField(
                blank=True,
                choices=[
                    ('new', 'New sale'),
                    ('expansion', 'More zones or locations'),
                    ('renewal', 'Renewal'),
                    ('prospecting', 'Prospecting lead'),
                ],
                db_default='',
                default='',
                help_text='Blank = not set',
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='opportunity',
            name='market',
            field=models.CharField(
                blank=True,
                choices=[('thailand', 'Thailand'), ('international', 'International')],
                db_default='',
                default='',
                help_text="Blank = taken from the company's country",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='opportunity',
            name='zone_count',
            field=models.PositiveIntegerField(
                blank=True, help_text='Zones in this deal; blank = not known', null=True),
        ),
        migrations.AddField(
            model_name='opportunity',
            name='is_partner',
            field=models.BooleanField(
                db_default=False, default=False, help_text='The company is, or wants to become, a reseller or partner'),
        ),
        migrations.AddField(
            model_name='opportunity',
            name='partner_company',
            field=models.ForeignKey(
                blank=True,
                help_text='The reseller or partner who brought this customer',
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='partner_opportunities',
                to='crm_app.company',
            ),
        ),
        migrations.AddField(
            model_name='opportunity',
            name='currency',
            field=models.CharField(
                blank=True,
                choices=[
                    ('USD', 'USD - US Dollar'),
                    ('THB', 'THB - Thai Baht'),
                    ('SGD', 'SGD - Singapore Dollar'),
                ],
                db_default='',
                default='',
                help_text="Currency of the expected value; blank = the billing entity's currency",
                max_length=3,
            ),
        ),
        migrations.AddField(
            model_name='opportunity',
            name='lost_reason',
            field=models.CharField(
                blank=True,
                choices=[
                    ('no_reply', 'No reply'),
                    ('competitor', 'Chose another supplier'),
                    ('price', 'Price'),
                    ('project_stopped', 'Project stopped or postponed'),
                    ('requirement', 'We could not meet a requirement'),
                    ('declined', 'Customer said no'),
                    ('duplicate', 'Duplicate of another deal'),
                    ('other', 'Other'),
                ],
                db_default='',
                default='',
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='opportunity',
            name='duplicate_of',
            field=models.ForeignKey(
                blank=True,
                help_text='The deal that is kept when this one is a second copy',
                null=True,
                on_delete=django.db.models.deletion.RESTRICT,
                related_name='duplicates',
                to='crm_app.opportunity',
            ),
        ),
        migrations.AddConstraint(
            model_name='opportunity',
            constraint=models.CheckConstraint(
                condition=models.Q(('duplicate_of', models.F('id')), _negated=True),
                name='opportunity_not_duplicate_of_itself',
            ),
        ),
        migrations.AddField(
            model_name='opportunity',
            name='next_step',
            field=models.CharField(blank=True, db_default='', default='', help_text='One line: what happens next', max_length=255),
        ),
    ]
