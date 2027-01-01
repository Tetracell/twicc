from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0197_session_mute_children"),
    ]

    operations = [
        migrations.AddField(
            model_name="session",
            name="orchestration_disabled_providers",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
