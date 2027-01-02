"""Follow-up dates, music-off date and a one-line remark per contract term (RenewalTracking).

One new, empty table; no existing table, row or behaviour changes. Reversing drops the table with
whatever was noted in it. Numbered 0113 because 0111 and 0112 belong to branches that were open
when this was written: whichever of them merges later needs its dependency moved to the newest one.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_app', '0110_sales_overview_fields'),
    ]

    operations = [
        migrations.CreateModel(
            name='RenewalTracking',
            fields=[
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('contract', models.OneToOneField(
                    help_text='The term that ends, not the renewal that follows it',
                    on_delete=django.db.models.deletion.CASCADE, primary_key=True,
                    related_name='renewal_tracking', serialize=False, to='crm_app.contract')),
                ('reminder_sent_on', models.DateField(
                    blank=True, help_text='Auto-renewing terms: when the one reminder was sent', null=True)),
                ('followup_1_on', models.DateField(blank=True, null=True)),
                ('followup_2_on', models.DateField(blank=True, null=True)),
                ('followup_3_on', models.DateField(blank=True, null=True)),
                ('followup_4_on', models.DateField(blank=True, null=True)),
                ('music_off_on', models.DateField(
                    blank=True, help_text='The day the music was, or will be, turned off. Recorded by people only',
                    null=True)),
                ('remark', models.CharField(blank=True, default='', help_text='One line', max_length=500)),
                ('updated_by_username', models.CharField(blank=True, default='', max_length=150)),
            ],
            options={'verbose_name': 'renewal follow-up record'},
        ),
    ]
