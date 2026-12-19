from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion as deletion

class Migration(migrations.Migration):
    dependencies=[("corporate_risk","0027_kri_agreement_signers"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name="KRIReviewWorkflow",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("state",models.CharField(choices=[("submitted","Submitted"),("under_review","Under Review"),("revision_required","Revision Required"),("verified","Verified")],max_length=24)),
            ("subject_hash",models.CharField(max_length=64)),
            ("updated_at",models.DateTimeField(auto_now=True)),
            ("kri",models.OneToOneField(on_delete=deletion.PROTECT,related_name="review_workflow",to="corporate_risk.corporatekridraft")),
            ("submitter",models.ForeignKey(on_delete=deletion.PROTECT,related_name="+",to=settings.AUTH_USER_MODEL)),
            ("reviewer",models.ForeignKey(blank=True,null=True,on_delete=deletion.PROTECT,related_name="+",to=settings.AUTH_USER_MODEL)),
        ],options={"permissions":[("submit_kri_review","Can submit KRI for BPO review"),("verify_kri_review","Can verify KRI for MRK")],
                   "constraints":[models.CheckConstraint(condition=models.Q(state__in=("submitted","under_review","revision_required","verified")),name="kri_wf_state_valid")]}),
        migrations.CreateModel(name="KRIReviewEvent",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("action",models.CharField(max_length=24)),
            ("from_state",models.CharField(max_length=24)),
            ("to_state",models.CharField(max_length=24)),
            ("subject_hash",models.CharField(max_length=64)),
            ("actor_name",models.CharField(max_length=150)),
            ("reason",models.TextField()),
            ("created_at",models.DateTimeField(auto_now_add=True)),
            ("actor",models.ForeignKey(on_delete=deletion.PROTECT,related_name="+",to=settings.AUTH_USER_MODEL)),
            ("workflow",models.ForeignKey(on_delete=deletion.PROTECT,related_name="events",to="corporate_risk.krireviewworkflow")),
        ],options={"ordering":("-created_at","-pk")}),
    ]
