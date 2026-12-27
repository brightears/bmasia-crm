"""Changes applied automatically, and undoing them.

Written by hand. Additive only: new columns, one index and new choices; no row is
changed. The text columns keep a default in the database, so the version of the
code that is still running while this deploys can go on adding rows.
"""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('agent_inbox', '0004_target_state_moved'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # Choices only: no database change.
        migrations.AlterField(
            model_name='changeproposal',
            name='target_collection',
            field=models.CharField(
                choices=[('company', 'Company'), ('contact', 'Contact'), ('task', 'Task'),
                         ('opportunity', 'Opportunity')],
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name='changeproposal',
            name='status',
            field=models.CharField(
                choices=[
                    ('proposed', 'Proposed'), ('accepted', 'Accepted'), ('edited', 'Accepted with edits'),
                    ('rejected', 'Rejected'), ('expired', 'Expired'), ('superseded', 'Superseded'),
                    ('failed', 'Failed'), ('auto_applied', 'Applied automatically'),
                    ('undone', 'Applied automatically, then undone'),
                ],
                default='proposed', max_length=12,
            ),
        ),
        migrations.AddField(
            model_name='changeproposal',
            name='wait_code',
            field=models.CharField(
                blank=True, db_default='', default='', max_length=40,
                help_text='Why this was not applied automatically when it was stored',
            ),
        ),
        migrations.AddField(
            model_name='changeproposal',
            name='wait_detail',
            field=models.CharField(blank=True, db_default='', default='', max_length=500),
        ),
        migrations.AddField(
            model_name='changeproposal',
            name='click_reasons',
            field=models.JSONField(
                blank=True, null=True,
                help_text='Why this change needs a person, as last shown (policy.click_reasons). '
                          'Null on rows from before this was kept',
            ),
        ),
        migrations.AddField(
            model_name='changeproposal',
            name='auto_applied_at',
            field=models.DateTimeField(
                blank=True, null=True, help_text='Set only when the change was applied without a person',
            ),
        ),
        migrations.AddField(
            model_name='changeproposal',
            name='undo_data',
            field=models.JSONField(
                blank=True, null=True,
                help_text='For an automatic change: the values before and after it, '
                          'and the version of a created record',
            ),
        ),
        migrations.AddField(
            model_name='changeproposal',
            name='undone_by',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='changeproposal',
            name='undone_by_username',
            field=models.CharField(blank=True, db_default='', default='', max_length=150),
        ),
        migrations.AddField(
            model_name='changeproposal',
            name='undone_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='changeproposal',
            name='undo_note',
            field=models.CharField(blank=True, db_default='', default='', max_length=1000),
        ),
        migrations.AddField(
            model_name='changeproposal',
            name='undo_audit_id',
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name='changeproposal',
            index=models.Index(fields=['proposer', 'auto_applied_at'], name='inbox_prop_auto_time'),
        ),
    ]
