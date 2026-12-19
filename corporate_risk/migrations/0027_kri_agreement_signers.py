from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies=[("corporate_risk","0026_kri_agreement"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.AddField(model_name="kriagreement",name=key+"_user",
            field=models.ForeignKey(settings.AUTH_USER_MODEL,blank=True,null=True,editable=False,
                on_delete=django.db.models.deletion.PROTECT,related_name="+"))
        for key in ("bpo","mrk","dir_bpo","dir_mrk")
    ]
