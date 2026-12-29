from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("risk", "0096_pi_control_assessment"),
    ]

    operations = [
        migrations.AddField(
            model_name="mrkwhatsappaudit",
            name="progress_snapshot",
            field=models.JSONField(default=dict, blank=True),
        ),
        migrations.AddField(
            model_name="mrkwhatsappaudit",
            name="progress_target_hash",
            field=models.CharField(
                max_length=64,
                default="",
                blank=True,
                db_index=True,
            ),
        ),
    ]
