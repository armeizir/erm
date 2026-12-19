from django.conf import settings
from django.db import models


class KRIAgreement(models.Model):
    number = models.CharField("Nomor BA", max_length=160, unique=True)
    meeting_date = models.DateField("Tanggal pembahasan")
    risk = models.ForeignKey("risk.ProfilRisikoKorporatItem", on_delete=models.PROTECT)
    proposer = models.CharField("BPO / unit", max_length=100)
    snapshot = models.JSONField(editable=False)
    snapshot_sha256 = models.CharField(max_length=64, editable=False)
    document = models.BinaryField(editable=False)
    document_sha256 = models.CharField(max_length=64, editable=False)
    created_by = models.CharField(max_length=150, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    bpo_user = models.ForeignKey(settings.AUTH_USER_MODEL, blank=True, null=True, editable=False, on_delete=models.PROTECT, related_name="+")
    mrk_user = models.ForeignKey(settings.AUTH_USER_MODEL, blank=True, null=True, editable=False, on_delete=models.PROTECT, related_name="+")
    dir_bpo_user = models.ForeignKey(settings.AUTH_USER_MODEL, blank=True, null=True, editable=False, on_delete=models.PROTECT, related_name="+")
    dir_mrk_user = models.ForeignKey(settings.AUTH_USER_MODEL, blank=True, null=True, editable=False, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ("-created_at", "-pk")
        verbose_name = "BA Kesepakatan KRI"
        verbose_name_plural = "BA Kesepakatan KRI"


class KRIAgreementItem(models.Model):
    agreement = models.ForeignKey(KRIAgreement, on_delete=models.PROTECT, related_name="items")
    kri = models.ForeignKey("corporate_risk.CorporateKRIDraft", on_delete=models.PROTECT,
                            related_name="agreement_items")

    class Meta:
        constraints = [models.UniqueConstraint(fields=("agreement", "kri"), name="unique_kri_agreement_item")]


class KRIAgreementEvidence(models.Model):
    agreement = models.OneToOneField(KRIAgreement, on_delete=models.PROTECT, related_name="evidence")
    pdf = models.BinaryField(editable=False)
    sha256 = models.CharField(max_length=64, editable=False)
    recorded_by = models.CharField(max_length=150, editable=False)
    recorded_at = models.DateTimeField(auto_now_add=True)
