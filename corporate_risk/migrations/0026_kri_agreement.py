from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("corporate_risk", "0025_corporate_kri_bu_domain")]
    operations = [
        migrations.CreateModel(
            name="KRIAgreement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.CharField(max_length=160, unique=True, verbose_name="Nomor BA")),
                ("meeting_date", models.DateField(verbose_name="Tanggal pembahasan")),
                ("proposer", models.CharField(max_length=100, verbose_name="BPO / unit")),
                ("snapshot", models.JSONField(editable=False)),
                ("snapshot_sha256", models.CharField(editable=False, max_length=64)),
                ("document", models.BinaryField(editable=False)),
                ("document_sha256", models.CharField(editable=False, max_length=64)),
                ("created_by", models.CharField(editable=False, max_length=150)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("risk", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="risk.profilrisikokorporatitem")),
            ],
            options={"ordering": ("-created_at", "-pk"), "verbose_name": "BA Kesepakatan KRI", "verbose_name_plural": "BA Kesepakatan KRI"},
        ),
        migrations.CreateModel(
            name="KRIAgreementItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("agreement", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="items", to="corporate_risk.kriagreement")),
                ("kri", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="agreement_items", to="corporate_risk.corporatekridraft")),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("agreement", "kri"), name="unique_kri_agreement_item")]},
        ),
        migrations.CreateModel(
            name="KRIAgreementEvidence",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("pdf", models.BinaryField(editable=False)),
                ("sha256", models.CharField(editable=False, max_length=64)),
                ("recorded_by", models.CharField(editable=False, max_length=150)),
                ("recorded_at", models.DateTimeField(auto_now_add=True)),
                ("agreement", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="evidence", to="corporate_risk.kriagreement")),
            ],
        ),
    ]
