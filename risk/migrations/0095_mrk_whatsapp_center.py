from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [('risk','0094_ews_kri_realization'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(name='MRKWhatsAppSchedule',fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('section',models.CharField(choices=[('mc','Monte Carlo 2026'),('profile','Profil Risiko 2027'),('kri','KRI 2027')],max_length=10,unique=True)),
            ('enabled',models.BooleanField(default=False)),('weekdays',models.JSONField(default=list)),
            ('hour',models.PositiveSmallIntegerField(default=8)),('minute',models.PositiveSmallIntegerField(default=0)),
            ('updated_at',models.DateTimeField(auto_now=True)),
            ('updated_by',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.CreateModel(name='MRKWhatsAppAudit',fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('section',models.CharField(choices=[('mc','Monte Carlo 2026'),('profile','Profil Risiko 2027'),('kri','KRI 2027')],max_length=10)),
            ('mode',models.CharField(max_length=12)),('status',models.CharField(max_length=20)),
            ('recipient_mask',models.CharField(max_length=40)),('profile_id_used',models.PositiveIntegerField()),
            ('created_at',models.DateTimeField(auto_now_add=True)),('updated_at',models.DateTimeField(auto_now=True)),
            ('actor',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,to=settings.AUTH_USER_MODEL)),
        ],options={'ordering':['-created_at','-pk']}),
    ]
