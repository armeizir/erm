from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [('risk','0090_whatsappmonitoringdelivery'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(name='ExecutiveMonthlyBrief', fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('year',models.PositiveSmallIntegerField(verbose_name='Tahun')),
            ('month',models.PositiveSmallIntegerField(validators=[MinValueValidator(1),MaxValueValidator(12)],verbose_name='Bulan')),
            ('drivers',models.TextField(blank=True,help_text='Maksimum 4 penyebab utama. Satu penyebab per baris.',verbose_name='Penyebab utama bulan ini')),
            ('concerns',models.TextField(blank=True,help_text='Maksimum 4 poin; satu per baris. Tulis “Tidak ada keputusan tambahan” jika tidak diperlukan.',verbose_name='Perhatian dan keputusan manajemen')),
            ('status',models.CharField(max_length=12,default='draft',choices=[('draft','Draft'),('submitted','Menunggu Review'),('published','Dipublikasikan'),('revision','Revisi')])),
            ('published_data',models.JSONField(default=dict,blank=True,editable=False)),
            ('published_at',models.DateTimeField(null=True,blank=True,editable=False)),
            ('updated_at',models.DateTimeField(auto_now=True)),
            ('risk',models.ForeignKey(to='risk.profilrisikokorporatitem',on_delete=django.db.models.deletion.PROTECT,verbose_name='Risiko korporat')),
            ('reviewer',models.ForeignKey(to=settings.AUTH_USER_MODEL,on_delete=django.db.models.deletion.PROTECT,related_name='executive_briefs_reviewed',limit_choices_to={'is_active':True,'is_staff':True},verbose_name='Reviewer')),
            ('published_by',models.ForeignKey(to=settings.AUTH_USER_MODEL,null=True,blank=True,editable=False,on_delete=django.db.models.deletion.PROTECT,related_name='+')),
            ('updated_by',models.ForeignKey(to=settings.AUTH_USER_MODEL,null=True,blank=True,editable=False,on_delete=django.db.models.deletion.PROTECT,related_name='+')),
        ], options={'ordering':['-year','-month','risk_id'],'verbose_name':'Ringkasan Eksekutif Bulanan','verbose_name_plural':'KORPORAT — Ringkasan Eksekutif Bulanan','constraints':[models.UniqueConstraint(fields=('risk','year','month'),name='unique_executive_brief_month')]}),
        migrations.CreateModel(name='ExecutiveMonthlyMitigation',fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('order',models.PositiveSmallIntegerField(default=1,verbose_name='Urutan')),
            ('name',models.TextField(verbose_name='Tindak lanjut / mitigasi bulan ini')),
            ('pic',models.CharField(max_length=200,verbose_name='PIC')),
            ('deadline',models.DateField(null=True,blank=True,verbose_name='Tenggat')),
            ('progress',models.PositiveSmallIntegerField(null=True,blank=True,validators=[MinValueValidator(0),MaxValueValidator(100)],verbose_name='Progres (%)')),
            ('obstacle',models.TextField(blank=True,verbose_name='Kendala / catatan')),
            ('brief',models.ForeignKey(to='risk.executivemonthlybrief',on_delete=django.db.models.deletion.CASCADE,related_name='mitigations')),
            ('source',models.ForeignKey(to='risk.rencanaperlakuanrisikokorporat',null=True,blank=True,on_delete=django.db.models.deletion.SET_NULL,verbose_name='Referensi rencana tahunan (opsional)')),
        ],options={'ordering':['order','pk'],'verbose_name':'Mitigasi Prioritas Bulanan','verbose_name_plural':'Mitigasi Prioritas Bulanan'}),
    ]
