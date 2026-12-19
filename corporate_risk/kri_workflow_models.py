from django.conf import settings
from django.db import models

class KRIReviewWorkflow(models.Model):
    STATES=(("submitted","Submitted"),("under_review","Under Review"),("revision_required","Revision Required"),("verified","Verified"))
    kri=models.OneToOneField("corporate_risk.CorporateKRIDraft",on_delete=models.PROTECT,related_name="review_workflow")
    state=models.CharField(max_length=24,choices=STATES)
    subject_hash=models.CharField(max_length=64)
    submitter=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="+")
    reviewer=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="+",null=True,blank=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        permissions=[("submit_kri_review","Can submit KRI for BPO review"),("verify_kri_review","Can verify KRI for MRK")]
        constraints=[models.CheckConstraint(condition=models.Q(state__in=("submitted","under_review","revision_required","verified")),name="kri_wf_state_valid")]

class KRIReviewEvent(models.Model):
    workflow=models.ForeignKey(KRIReviewWorkflow,on_delete=models.PROTECT,related_name="events")
    action=models.CharField(max_length=24)
    from_state=models.CharField(max_length=24)
    to_state=models.CharField(max_length=24)
    subject_hash=models.CharField(max_length=64)
    actor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="+")
    actor_name=models.CharField(max_length=150)
    reason=models.TextField()
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=("-created_at","-pk")
