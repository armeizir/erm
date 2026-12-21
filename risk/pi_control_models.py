"""Separate assessment evidence; never write legacy control rating or exposure."""
from django.conf import settings
from django.db import models
from .pi_control_core import ANSWERS, QUESTIONS

class PIControlAssessment(models.Model):
    unit_risk=models.ForeignKey("risk.ReAssessmentItem",null=True,blank=True,on_delete=models.PROTECT,related_name="pi_control_assessments",verbose_name="Item risiko unit")
    corporate_cause=models.ForeignKey("risk.ProfilRisikoKorporatPenyebab",null=True,blank=True,on_delete=models.PROTECT,related_name="pi_control_assessments",verbose_name="Penyebab risiko korporat")
    unit=models.ForeignKey("auth.Group",on_delete=models.PROTECT,editable=False,verbose_name="BID/UB")
    period=models.DateField(verbose_name="Tanggal penilaian")
    control_snapshot=models.TextField(editable=False)
    subject_hash=models.CharField(max_length=64,editable=False)
    method_version=models.CharField(max_length=100,editable=False)
    q1=models.CharField(max_length=7,choices=ANSWERS,verbose_name=QUESTIONS[0])
    q2=models.CharField(max_length=7,choices=ANSWERS,verbose_name=QUESTIONS[1])
    q3=models.CharField(max_length=7,choices=ANSWERS,verbose_name=QUESTIONS[2])
    score=models.PositiveSmallIntegerField(editable=False)
    rating=models.CharField(max_length=32,editable=False)
    factor=models.DecimalField(max_digits=3,decimal_places=2,editable=False)
    evidence=models.CharField(max_length=500,verbose_name="Referensi bukti (nomor dokumen / lokasi internal)")
    note=models.TextField(verbose_name="Dasar penilaian dan keterbatasan data")
    submitted_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,editable=False)
    submitted_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        verbose_name="Penilaian Efektivitas Kontrol (PI MRK-02)"
        verbose_name_plural="Penilaian Efektivitas Kontrol (PI MRK-02)"
        ordering=("-period","-pk")
        permissions=[("review_picontrolassessment","Dapat melakukan review penilaian kontrol PI MRK-02")]
        constraints=[models.CheckConstraint(condition=(models.Q(unit_risk__isnull=False,corporate_cause__isnull=True)|models.Q(unit_risk__isnull=True,corporate_cause__isnull=False)),name="pi_control_exactly_one_subject")]
    def __str__(self):
        return f"{self.unit} | {self.period} | {self.rating}"

class PIControlReview(models.Model):
    assessment=models.OneToOneField(PIControlAssessment,on_delete=models.PROTECT,related_name="review")
    decision=models.CharField(max_length=12,choices=[("verified","Diverifikasi"),("returned","Dikembalikan")])
    note=models.TextField()
    reviewed_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    reviewed_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        verbose_name="Riwayat review kontrol PI MRK-02"
        verbose_name_plural="Riwayat review kontrol PI MRK-02"
