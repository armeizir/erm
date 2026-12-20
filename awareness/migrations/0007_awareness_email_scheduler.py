import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("awareness", "0006_awarenessunittarget"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="AwarenessEmailSchedule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("recipient", models.EmailField(max_length=254)),
                ("enabled", models.BooleanField(default=False)),
                ("frequency", models.CharField(choices=[("once", "Satu kali"), ("daily", "Harian"), ("weekly", "Mingguan")], default="weekly", max_length=8)),
                ("weekdays", models.CharField(blank=True, default="0,3", max_length=13)),
                ("start_date", models.DateField()),
                ("end_date", models.DateField()),
                ("send_time", models.TimeField()),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("campaign", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="email_schedule", to="awareness.awarenesscampaign")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name="AwarenessEmailDelivery",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("scheduled_date", models.DateField()),
                ("scheduled_time", models.TimeField()),
                ("recipient", models.EmailField(max_length=254)),
                ("status", models.CharField(choices=[("processing", "Sedang diproses / perlu cek"), ("accepted", "Diterima backend email"), ("unconfirmed", "Gagal / belum terkonfirmasi"), ("cancelled", "Dibatalkan sebelum dikirim")], default="processing", max_length=12)),
                ("detail", models.CharField(blank=True, default="", max_length=160)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("campaign", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="email_deliveries", to="awareness.awarenesscampaign")),
            ],
            options={"ordering": ("-scheduled_date", "-created_at"),
                     "constraints": [models.UniqueConstraint(fields=("campaign", "scheduled_date"), name="awareness_email_once_per_day")]},
        ),
    ]
