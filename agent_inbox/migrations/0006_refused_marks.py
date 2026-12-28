"""Values a person refused are still recognised after a purge has removed them.

Written by hand. Additive only: one nullable column; no row is changed.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('agent_inbox', '0005_auto_apply')]

    operations = [
        migrations.AddField(
            model_name='changeproposal',
            name='refused_marks',
            field=models.JSONField(
                blank=True, null=True,
                help_text='Set when a purge removes values a person refused: keyed hashes of them, so that they are '
                          'still recognised (auto_apply.refused_marks). No readable text',
            ),
        ),
    ]
