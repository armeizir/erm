from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion as deletion

class Migration(migrations.Migration):
    dependencies=[("corporate_risk","0028_kri_review_workflow"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name="KRIMonitorSetup",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("subject_hash",models.CharField(max_length=64)),("evidence_hash",models.CharField(max_length=64)),("config",models.JSONField()),
            ("start_date",models.DateField()),("grace_days",models.PositiveSmallIntegerField()),("created_at",models.DateTimeField(auto_now_add=True)),
            ("agreement",models.ForeignKey(on_delete=deletion.PROTECT,to="corporate_risk.kriagreement")),
            ("kri",models.OneToOneField(on_delete=deletion.PROTECT,related_name="monitor_setup",to="corporate_risk.corporatekridraft")),
            ("created_by",models.ForeignKey(on_delete=deletion.PROTECT,related_name="+",to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.CreateModel(name="KRIRealization",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("period_start",models.DateField()),("period_end",models.DateField()),("deadline",models.DateField()),
            ("attempt",models.PositiveIntegerField()),("value",models.CharField(max_length=48)),
            ("status",models.CharField(choices=[("Aman","Aman"),("Hati-hati","Hati-hati"),("Bahaya","Bahaya")],max_length=16)),
            ("state",models.CharField(choices=[("submitted","Diajukan"),("verified","Diverifikasi"),("returned","Dikembalikan")],default="submitted",max_length=16)),
            ("evidence_ref",models.CharField(max_length=500)),("evidence_pdf",models.BinaryField(blank=True,default=bytes,editable=False)),
            ("evidence_hash",models.CharField(blank=True,max_length=64)),("note",models.TextField(blank=True)),
            ("submitted_at",models.DateTimeField(auto_now_add=True)),("reviewed_at",models.DateTimeField(blank=True,null=True)),("review_note",models.TextField(blank=True)),
            ("setup",models.ForeignKey(on_delete=deletion.PROTECT,related_name="realizations",to="corporate_risk.krimonitorsetup")),
            ("submitted_by",models.ForeignKey(on_delete=deletion.PROTECT,related_name="+",to=settings.AUTH_USER_MODEL)),
            ("reviewed_by",models.ForeignKey(blank=True,null=True,on_delete=deletion.PROTECT,related_name="+",to=settings.AUTH_USER_MODEL)),
        ],options={"ordering":("-period_start","-attempt"),"constraints":[
            models.UniqueConstraint(fields=("setup","period_start","attempt"),name="kri_real_unique_attempt"),
            models.CheckConstraint(condition=models.Q(state__in=("submitted","verified","returned")),name="kri_real_state_valid"),
            models.CheckConstraint(condition=models.Q(status__in=("Aman","Hati-hati","Bahaya")),name="kri_real_color_valid"),
        ]})
    ]
