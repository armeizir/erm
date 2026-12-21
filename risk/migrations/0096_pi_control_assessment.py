from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies=[("risk","0095_mrk_whatsapp_center"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name="PIControlAssessment",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("period",models.DateField(verbose_name="Tanggal penilaian")),
            ("control_snapshot",models.TextField(editable=False)),
            ("subject_hash",models.CharField(max_length=64,editable=False)),
            ("method_version",models.CharField(max_length=100,editable=False)),
            ("q1",models.CharField(max_length=7,choices=[("yes","Ya"),("partial","Sebagian"),("no","Tidak")],verbose_name="Apakah kontrol dapat langsung menangani penyebab/dampak risiko?")),
            ("q2",models.CharField(max_length=7,choices=[("yes","Ya"),("partial","Sebagian"),("no","Tidak")],verbose_name="Apakah kontrol resmi telah didokumentasikan dan dikomunikasikan?")),
            ("q3",models.CharField(max_length=7,choices=[("yes","Ya"),("partial","Sebagian"),("no","Tidak")],verbose_name="Apakah kontrol telah diterapkan dalam kegiatan secara konsisten?")),
            ("score",models.PositiveSmallIntegerField(editable=False)),
            ("rating",models.CharField(max_length=32,editable=False)),
            ("factor",models.DecimalField(max_digits=3,decimal_places=2,editable=False)),
            ("evidence",models.CharField(max_length=500,verbose_name="Referensi bukti (nomor dokumen / lokasi internal)")),
            ("note",models.TextField(verbose_name="Dasar penilaian dan keterbatasan data")),
            ("submitted_at",models.DateTimeField(auto_now_add=True)),
            ("unit_risk",models.ForeignKey(to="risk.reassessmentitem",null=True,blank=True,on_delete=django.db.models.deletion.PROTECT,related_name="pi_control_assessments",verbose_name="Item risiko unit")),
            ("corporate_cause",models.ForeignKey(to="risk.profilrisikokorporatpenyebab",null=True,blank=True,on_delete=django.db.models.deletion.PROTECT,related_name="pi_control_assessments",verbose_name="Penyebab risiko korporat")),
            ("unit",models.ForeignKey(to="auth.group",on_delete=django.db.models.deletion.PROTECT,editable=False,verbose_name="BID/UB")),
            ("submitted_by",models.ForeignKey(to=settings.AUTH_USER_MODEL,on_delete=django.db.models.deletion.PROTECT,editable=False)),
        ],options={"verbose_name":"Penilaian Efektivitas Kontrol (PI MRK-02)","verbose_name_plural":"Penilaian Efektivitas Kontrol (PI MRK-02)","ordering":("-period","-pk"),"permissions":[("review_picontrolassessment","Dapat melakukan review penilaian kontrol PI MRK-02")],"constraints":[models.CheckConstraint(condition=(models.Q(unit_risk__isnull=False,corporate_cause__isnull=True)|models.Q(unit_risk__isnull=True,corporate_cause__isnull=False)),name="pi_control_exactly_one_subject")]}),
        migrations.CreateModel(name="PIControlReview",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("decision",models.CharField(max_length=12,choices=[("verified","Diverifikasi"),("returned","Dikembalikan")])),
            ("note",models.TextField()),
            ("reviewed_at",models.DateTimeField(auto_now_add=True)),
            ("assessment",models.OneToOneField(to="risk.picontrolassessment",on_delete=django.db.models.deletion.PROTECT,related_name="review")),
            ("reviewed_by",models.ForeignKey(to=settings.AUTH_USER_MODEL,on_delete=django.db.models.deletion.PROTECT)),
        ],options={"verbose_name":"Riwayat review kontrol PI MRK-02","verbose_name_plural":"Riwayat review kontrol PI MRK-02"}),
    ]
