from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [("corporate_risk", "0025_monte_carlo_limits"), ("risk", "0093_ews_fx_monitoring")]
    operations = [migrations.CreateModel(name="CorporateKRIDraft", fields=[
        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
        ("risk", models.ForeignKey("risk.ProfilRisikoKorporatItem", on_delete=django.db.models.deletion.PROTECT, related_name="draft_kri_register")),
        ('code', models.CharField(max_length=80)),
        ('domain', models.CharField(max_length=2, choices=[("TI", "TI"), ("OT", "OT")])),
        ('category', models.CharField(max_length=100)),
        ('indicator', models.TextField()),
        ('green', models.TextField()),
        ('yellow', models.TextField()),
        ('red', models.TextField()),
        ('frequency', models.CharField(max_length=50)),
        ('pic', models.TextField()),
        ('evidence', models.TextField()),
        ('source_notes', models.JSONField(default=dict, blank=True)),
        ('review_notes', models.TextField(blank=True, default="")),
        ('source_sha256', models.CharField(max_length=64)),
        ('source_file', models.CharField(max_length=255)),
        ('source_page', models.PositiveIntegerField(default=1)),
        ('revision', models.CharField(max_length=20, default="R1")),
        ('proposer', models.CharField(max_length=100, default="UB INFRA")),
        ('status', models.CharField(max_length=20, choices=[("draft", "Draft")], default="draft", editable=False)),
    ], options={"verbose_name": "Draft KRI Korporat", "verbose_name_plural": "Draft KRI Korporat", "ordering": ("domain", "code"), "constraints": [models.UniqueConstraint(fields=("risk", "code"), name="uniq_corp_kri_draft_code"), models.CheckConstraint(condition=models.Q(status="draft"), name="corp_kri_draft_only")]})]
