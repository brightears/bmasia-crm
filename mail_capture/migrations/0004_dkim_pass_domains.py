# Additive: one new nullable column on a mail_capture table; no crm_app table is touched.
# The same short lock timeout as the migrations before it, both ways.

from django.db import migrations, models


def set_lock_timeout(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute("SET LOCAL lock_timeout = '5s'")


class Migration(migrations.Migration):

    dependencies = [
        ('mail_capture', '0003_first_run'),
    ]

    operations = [
        migrations.RunPython(set_lock_timeout, migrations.RunPython.noop, elidable=False),
        migrations.AddField(
            model_name='mailmessage',
            name='dkim_pass_domains',
            field=models.JSONField(blank=True, help_text="The domains whose signature on this copy Gmail found valid, from its own Authentication-Results header; empty: none, null: stored before this was kept. Proof of the sender only when it is the domain of the From address (parse.sender_is_proven)", null=True),
        ),
        migrations.RunPython(migrations.RunPython.noop, set_lock_timeout, elidable=False),
    ]
