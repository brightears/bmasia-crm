from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('mail_to_crm', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='mailreadstate',
            name='reported_weight',
            field=models.PositiveSmallIntegerField(default=0, help_text='How important it was when it was last listed; it is listed again only when that grows'),
        ),
    ]
