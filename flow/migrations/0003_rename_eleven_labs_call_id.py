from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('flow', '0002_initial'),
    ]

    operations = [
        migrations.RenameField(
            model_name='aicalllog',
            old_name='eleven_labs_call_id',
            new_name='external_call_id',
        ),
    ]
