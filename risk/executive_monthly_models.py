from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models


class ExecutiveMonthlyBrief(models.Model):
    risk = models.ForeignKey('risk.ProfilRisikoKorporatItem', on_delete=models.PROTECT, verbose_name='Risiko korporat')
    year = models.PositiveSmallIntegerField(verbose_name='Tahun')
    month = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(12)], verbose_name='Bulan')
    drivers = models.TextField(blank=True, help_text='Maksimum 4 penyebab utama. Satu penyebab per baris.', verbose_name='Penyebab utama bulan ini')
    concerns = models.TextField(blank=True, help_text='Maksimum 4 poin; satu per baris. Tulis “Tidak ada keputusan tambahan” jika tidak diperlukan.', verbose_name='Perhatian dan keputusan manajemen')
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='executive_briefs_reviewed', limit_choices_to={'is_active': True, 'is_staff': True}, verbose_name='Reviewer')
    status = models.CharField(max_length=12, default='draft', choices=[('draft','Draft'),('submitted','Menunggu Review'),('published','Dipublikasikan'),('revision','Revisi')])
    published_data = models.JSONField(default=dict, blank=True, editable=False)
    published_at = models.DateTimeField(null=True, blank=True, editable=False)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, editable=False, on_delete=models.PROTECT, related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, editable=False, on_delete=models.PROTECT, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-year','-month','risk_id']
        verbose_name = 'Ringkasan Eksekutif Bulanan'
        verbose_name_plural = 'KORPORAT — Ringkasan Eksekutif Bulanan'
        constraints = [models.UniqueConstraint(fields=['risk','year','month'], name='unique_executive_brief_month')]

    def clean(self):
        super().clean()
        errors = {}
        if self.risk_id and self.year != self.risk.summary.tahun:
            errors['year'] = 'Tahun harus sesuai tahun profil risiko korporat.'
        for field in ('drivers','concerns'):
            if len([x for x in getattr(self,field).splitlines() if x.strip()]) > 4:
                errors[field] = 'Maksimum 4 poin.'
        if self.reviewer_id and (not self.reviewer.is_active or not self.reviewer.is_staff):
            errors['reviewer'] = 'Reviewer harus pengguna staff aktif.'
        if self.pk:
            previous = type(self).objects.get(pk=self.pk)
            if previous.published_data and any(getattr(self,f) != getattr(previous,f) for f in ('risk_id','year','month')):
                errors['month'] = 'Identitas ringkasan yang pernah dipublikasikan tidak dapat dipindahkan.'
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f'{self.risk} — {self.month:02d}/{self.year}'


class ExecutiveMonthlyMitigation(models.Model):
    brief = models.ForeignKey(ExecutiveMonthlyBrief, on_delete=models.CASCADE, related_name='mitigations')
    order = models.PositiveSmallIntegerField(default=1, verbose_name='Urutan')
    source = models.ForeignKey('risk.RencanaPerlakuanRisikoKorporat', null=True, blank=True, on_delete=models.SET_NULL, verbose_name='Referensi rencana tahunan (opsional)')
    name = models.TextField(verbose_name='Tindak lanjut / mitigasi bulan ini')
    pic = models.CharField(max_length=200, verbose_name='PIC')
    deadline = models.DateField(null=True, blank=True, verbose_name='Tenggat')
    progress = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MinValueValidator(0),MaxValueValidator(100)], verbose_name='Progres (%)')
    obstacle = models.TextField(blank=True, verbose_name='Kendala / catatan')
    class Meta:
        ordering = ['order','pk']
        verbose_name = 'Mitigasi Prioritas Bulanan'
        verbose_name_plural = 'Mitigasi Prioritas Bulanan'

    def clean(self):
        super().clean()
        if self.source_id and self.brief_id and self.source.risiko_korporat_id != self.brief.risk_id:
            raise ValidationError({'source':'Rencana harus berasal dari risiko korporat yang sama.'})

    def __str__(self):
        return self.name[:100]
