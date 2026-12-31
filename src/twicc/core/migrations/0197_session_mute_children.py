from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0196_artifactbookmark_link_hosts"),
    ]

    operations = [
        migrations.AddField(
            model_name="session",
            name="mute_children",
            field=models.BooleanField(default=False),
        ),
    ]
