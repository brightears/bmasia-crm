"""Clean-ups after a mail purge that are not finished, so that a later run can finish them.

Written by hand. Additive only: one new table.
"""
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('agent_inbox', '0006_refused_marks')]

    operations = [
        migrations.CreateModel(
            name='UnfinishedRedaction',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('source_system', models.CharField(
                    choices=[('gmail', 'Gmail'), ('google_chat', 'Google Chat'), ('calendar', 'Calendar'),
                             ('phone', 'Phone'), ('sheet', 'Google Sheet'), ('drive', 'Google Drive'),
                             ('agent', 'Agent conversation'), ('crm', 'CRM record'),
                             ('manual', 'Entered by a person'), ('other', 'Other')],
                    max_length=20)),
                ('source_ref', models.CharField(max_length=500)),
                ('attempts', models.PositiveIntegerField(
                    default=0, help_text='Failed attempts. 0: being done now, or interrupted')),
                ('last_error', models.CharField(
                    blank=True, default='', help_text='Class name of the last error, never its message',
                    max_length=100)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('last_tried_at', models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                'ordering': ['last_tried_at', 'id'],
                'constraints': [models.UniqueConstraint(
                    fields=('source_system', 'source_ref'), name='inbox_unfinished_redact_unique')],
            },
        ),
    ]
