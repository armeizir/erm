from django.conf import settings
from django.db import models

class KRIMonitorSetup(models.Model):
    kri=models.OneToOneField("corporate_risk.CorporateKRIDraft",on_delete=models.PROTECT,related_name="monitor_setup")
    agreement=models.ForeignKey("corporate_risk.KRIAgreement",on_delete=models.PROTECT)
    subject_hash=models.CharField(max_length=64)
    evidence_hash=models.CharField(max_length=64)
    config=models.JSONField()
    start_date=models.DateField()
    grace_days=models.PositiveSmallIntegerField()
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="+")
    created_at=models.DateTimeField(auto_now_add=True)

class KRIRealization(models.Model):
    setup=models.ForeignKey(KRIMonitorSetup,on_delete=models.PROTECT,related_name="realizations")
    period_start=models.DateField()
    period_end=models.DateField()
    deadline=models.DateField()
    attempt=models.PositiveIntegerField()
    value=models.CharField(max_length=48)
    status=models.CharField(max_length=16,choices=[("Aman","Aman"),("Hati-hati","Hati-hati"),("Bahaya","Bahaya")])
    state=models.CharField(max_length=16,choices=[("submitted","Diajukan"),("verified","Diverifikasi"),("returned","Dikembalikan")],default="submitted")
    evidence_ref=models.CharField(max_length=500)
    evidence_pdf=models.BinaryField(blank=True,default=bytes,editable=False)
    evidence_hash=models.CharField(max_length=64,blank=True)
    note=models.TextField(blank=True)
    submitted_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="+")
    submitted_at=models.DateTimeField(auto_now_add=True)
    reviewed_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="+",null=True,blank=True)
    reviewed_at=models.DateTimeField(null=True,blank=True)
    review_note=models.TextField(blank=True)
    class Meta:
        ordering=("-period_start","-attempt")
        constraints=[
            models.UniqueConstraint(fields=("setup","period_start","attempt"),name="kri_real_unique_attempt"),
            models.CheckConstraint(condition=models.Q(state__in=("submitted","verified","returned")),name="kri_real_state_valid"),
            models.CheckConstraint(condition=models.Q(status__in=("Aman","Hati-hati","Bahaya")),name="kri_real_color_valid"),
        ]
