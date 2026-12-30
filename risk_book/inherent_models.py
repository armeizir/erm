from django.conf import settings
from django.db import models


class InherentRiskJustification(models.Model):
    risk = models.OneToOneField(
        "risk.ProfilRisikoKorporatItem",
        on_delete=models.CASCADE,
        related_name="book_inherent_justification",
    )
    likelihood = models.TextField(blank=True, max_length=1600)
    impact = models.TextField(blank=True, max_length=1600)
    reference = models.CharField(max_length=250, blank=True)
    assessment_hash = models.CharField(max_length=64)

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["risk_id"]
        verbose_name = "Justifikasi Risiko Inheren"
        verbose_name_plural = "Justifikasi Risiko Inheren"

    def __str__(self):
        return str(self.risk)
