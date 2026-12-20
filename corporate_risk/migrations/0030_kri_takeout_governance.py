from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion as deletion

class Migration(migrations.Migration):
    dependencies=[("corporate_risk","0029_kri_monitoring"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name="KRITakeOutEvent",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("action",models.CharField(max_length=24)),("actor_name",models.CharField(max_length=150)),
            ("reason",models.TextField()),("snapshot",models.JSONField()),("created_at",models.DateTimeField(auto_now_add=True)),
            ("kri",models.ForeignKey(on_delete=deletion.PROTECT,related_name="takeout_events",to="corporate_risk.corporatekridraft")),
            ("replacement",models.ForeignKey(blank=True,null=True,on_delete=deletion.PROTECT,related_name="+",to="corporate_risk.corporatekridraft")),
            ("actor",models.ForeignKey(on_delete=deletion.PROTECT,related_name="+",to=settings.AUTH_USER_MODEL)),
        ],options={"ordering":("-pk",),"constraints":[models.CheckConstraint(condition=models.Q(action__in=("approved","rejected","clarification","resubmitted")),name="kri_takeout_action_valid")]}),
        migrations.CreateModel(name="KRIWeightApproval",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("group_key",models.CharField(db_index=True,max_length=255)),("actor_name",models.CharField(max_length=150)),
            ("mode",models.CharField(max_length=16)),("reason",models.TextField()),("signature",models.CharField(max_length=64)),
            ("snapshot",models.JSONField()),("weights",models.JSONField()),("created_at",models.DateTimeField(auto_now_add=True)),
            ("anchor",models.ForeignKey(on_delete=deletion.PROTECT,related_name="+",to="corporate_risk.corporatekridraft")),
            ("actor",models.ForeignKey(on_delete=deletion.PROTECT,related_name="+",to=settings.AUTH_USER_MODEL)),
        ],options={"ordering":("-pk",),"constraints":[models.CheckConstraint(condition=models.Q(mode__in=("equal","proportional","manual")),name="kri_weight_mode_valid")]}),
    ]
