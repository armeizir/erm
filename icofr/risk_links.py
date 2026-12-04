"""Explicit ERM-to-RCM mapping. Never modifies ERM risk calculations."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class SPINRiskLink(models.Model):
    risk_item = models.ForeignKey('risk.ReAssessmentItem', on_delete=models.PROTECT,
        null=True, blank=True, related_name='spin_links', verbose_name='Risiko Bidang/Unit Bisnis')
    corporate_risk = models.ForeignKey('risk.ProfilRisikoKorporatItem', on_delete=models.PROTECT,
        null=True, blank=True, related_name='spin_links', verbose_name='Risiko Korporat')
    entry = models.ForeignKey('icofr.RCMEntry', on_delete=models.PROTECT,
        related_name='erm_links', verbose_name='Baris risiko dan kontrol RCM')
    rationale = models.TextField(verbose_name='Dasar keterkaitan risiko dan kontrol')
    active = models.BooleanField(default=True, verbose_name='Aktif')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='+', editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='+', editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Keterkaitan Risiko–SPIN'
        verbose_name_plural = 'Keterkaitan Risiko–SPIN'
        ordering = ('-active', 'pk')
        constraints = [
            models.CheckConstraint(condition=(Q(risk_item__isnull=False, corporate_risk__isnull=True) |
                Q(risk_item__isnull=True, corporate_risk__isnull=False)), name='spin_link_one_risk'),
            models.UniqueConstraint(fields=('risk_item', 'entry'), name='spin_link_unit_unique'),
            models.UniqueConstraint(fields=('corporate_risk', 'entry'), name='spin_link_corp_unique'),
        ]

    def clean(self):
        super().clean()
        if bool(self.risk_item_id) == bool(self.corporate_risk_id):
            raise ValidationError('Pilih tepat satu risiko: Bidang/Unit Bisnis atau Korporat.')
        if not (self.rationale or '').strip():
            raise ValidationError({'rationale': 'Isi dasar keterkaitan agar pemetaan dapat ditelaah.'})
        if self.entry_id:
            # Do not call RCMEntry.clean(): that method prevents editing a locked
            # RCM. Linking an existing Final entry does not edit the RCM itself.
            if (self.entry.risk.rcm_set_id != self.entry.rcm_set_id or
                    self.entry.control.rcm_set_id != self.entry.rcm_set_id):
                raise ValidationError({'entry': 'Risiko dan kontrol harus berasal dari RCM yang sama.'})
            if self.active and self.entry.rcm_set.status != 'FINAL':
                raise ValidationError({'entry': 'Pemetaan aktif harus menggunakan RCM Final.'})

    def __str__(self):
        return f'ERM #{self.risk_item_id or self.corporate_risk_id} → RCM #{self.entry_id}'
