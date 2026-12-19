"""Corporate EWS: configuration, immutable review snapshots, delivery audit."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models

SOURCES = [('actual', 'Aktual indikator (terverifikasi)'), ('forecast', 'Prediksi metric (RiskForecastResult)'),
           ('baseline', 'Baseline korporat'), ('worst', 'Worst Case korporat'),
           ('best', 'Best Case korporat'), ('probability', 'Probabilitas tidak tercapai (%)'),
           ('loss', 'Potential loss korporat'), ('fx_deviation', 'Kurs USD: deviasi merugikan (%)'), ('fx_impact', 'Kurs USD: tambahan beban arus kas (Rp)'), ('kri_realization', 'KRI realisasi terverifikasi MRK')]
LEVELS = [('normal', 'Normal'), ('watch', 'Waspada'), ('critical', 'Kritis'), ('insufficient', 'Data Belum Memadai')]
STATES = [('pending', 'Menunggu Pairing'), ('revision', 'Perlu Perbaikan'), ('rejected', 'Ditolak'),
          ('approved', 'Disetujui / antre email'), ('sending', 'Sedang dikirim'), ('sent', 'Terkirim'),
          ('uncertain', 'Pengiriman perlu diperiksa'), ('superseded', 'Digantikan data baru')]

class EWSRule(models.Model):
    name = models.CharField('Nama aturan', max_length=200)
    risk = models.ForeignKey('risk.ProfilRisikoKorporatItem', on_delete=models.PROTECT, verbose_name='Risiko korporat')
    metric = models.ForeignKey('corporate_risk.RiskMetric', null=True, blank=True, on_delete=models.PROTECT, verbose_name='Metric (wajib untuk aktual/prediksi metric)')
    unit = models.ForeignKey('auth.Group', on_delete=models.PROTECT, verbose_name='Unit penugasan pairing')
    pic = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name='PIC penerima email')
    kri_setup = models.OneToOneField('corporate_risk.KRIMonitorSetup', blank=True, null=True, editable=False, on_delete=models.PROTECT, related_name='ews_rule')
    kri_activation = models.CharField(blank=True, editable=False, max_length=32)
    source = models.CharField('Sumber nilai', max_length=20, choices=SOURCES)
    scenario = models.CharField('Scenario type prediksi metric', max_length=20, blank=True, help_text='Harus sama dengan scenario_type sumber; kosong hanya cocok sumber kosong.')
    confidence = models.CharField('Confidence level prediksi metric', max_length=10, blank=True, help_text='Contoh P50. Harus cocok dengan confidence_level sumber.')
    direction = models.CharField('Arah peringatan', max_length=10, choices=[('high', 'Nilai >= batas semakin berisiko'), ('low', 'Nilai <= batas semakin berisiko')])
    warning = models.DecimalField('Batas Waspada (termasuk sama dengan)', max_digits=24, decimal_places=4)
    critical = models.DecimalField('Batas Kritis (termasuk sama dengan)', max_digits=24, decimal_places=4)
    value_unit = models.CharField('Satuan nilai', max_length=50, help_text='Sesuai sumber, mis. Rp, hari, %. Batas memakai satuan ini.')
    max_age_days = models.PositiveSmallIntegerField('Umur maksimum data (hari)', default=45, validators=[MinValueValidator(1), MaxValueValidator(366)])
    recommendation = models.TextField('Usulan tindak lanjut untuk PIC', help_text='Diperiksa pairing sebelum dikirim.')
    due_days = models.PositiveSmallIntegerField('Tenggat sejak email terkirim (hari)', default=7, validators=[MinValueValidator(1), MaxValueValidator(365)])
    active = models.BooleanField('Aktif', default=False, help_text='Aktifkan sesudah ambang, sumber, PIC, dan penugasan pairing diperiksa.')
    last_level = models.CharField('Status evaluasi', max_length=15, choices=LEVELS, blank=True, editable=False)
    last_detail = models.CharField('Hasil evaluasi', max_length=250, blank=True, editable=False)
    checked_at = models.DateTimeField('Terakhir diperiksa', null=True, editable=False)
    class Meta:
        verbose_name = 'Aturan EWS Korporat'
        verbose_name_plural = 'EWS — Pengaturan Risiko Korporat'
        ordering = ['risk_id', 'name']
    def __str__(self): return self.name
    def clean(self):
        errors = {}
        if self.warning is not None and self.critical is not None:
            if (self.direction == 'high' and self.warning >= self.critical) or (self.direction == 'low' and self.warning <= self.critical):
                errors['critical'] = 'Batas harus berurutan: high Waspada < Kritis; low Waspada > Kritis.'
        if self.source in {'actual', 'forecast'} and not self.metric_id:
            errors['metric'] = 'Sumber ini memerlukan metric.'
        if self.metric_id and self.risk_id and self.metric.corporate_risk_item_id != self.risk_id:
            errors['metric'] = 'Metric harus berasal dari risiko yang dipilih.'
        if self.source in {'actual', 'forecast'} and self.metric_id and self.value_unit.strip() != self.metric.unit.strip():
            errors['value_unit'] = 'Satuan harus sama dengan satuan metric sumber.'
        if self.source == 'probability' and self.warning is not None and self.critical is not None and (self.direction != 'high' or self.value_unit.strip() != '%' or not (0 <= self.warning < self.critical <= 100)):
            errors['warning'] = 'Probabilitas memakai arah high, satuan %, dan batas 0–100.'
        if self.source in {'fx_deviation','fx_impact'}:
            expected = '%' if self.source == 'fx_deviation' else 'Rp'
            if self.direction != 'high' or self.value_unit != expected:
                errors['value_unit'] = 'Sumber kurs memakai arah high dan satuan ' + expected + '.'
            if self.warning is not None and self.warning <= 0:
                errors['warning'] = 'Batas Waspada harus positif; Kritis harus lebih besar.'
        if self.pic_id and (not self.pic.is_active or not self.pic.email):
            errors['pic'] = 'PIC harus aktif dan mempunyai email.'
        if self.active and self.unit_id:
            from .models import PenugasanUnitBisnis
            pairing = PenugasanUnitBisnis.objects.filter(unit_bisnis_id=self.unit_id, peran='PAIRING_OFFICER', aktif=True, user__is_active=True)
            if pairing.count() != 1:
                errors['unit'] = 'Harus ada tepat satu Pairing Officer aktif untuk unit ini.'
        if self.source == 'kri_realization':
            from corporate_risk.kri_ews import validate_binding
            validate_binding(self)
        elif self.kri_setup_id or self.kri_activation:
            errors['source'] = 'Aturan terikat KRI tidak boleh diubah menjadi sumber lain.'
        if errors: raise ValidationError(errors)

class EWSAlert(models.Model):
    rule = models.ForeignKey(EWSRule, on_delete=models.PROTECT, related_name='alerts', verbose_name='Aturan')
    fingerprint = models.CharField(max_length=64, editable=False)
    level = models.CharField('Status risiko', max_length=15, choices=LEVELS)
    snapshot = models.JSONField('Data dan isi email yang direview', default=dict)
    pairing = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name='+', verbose_name='Pairing peninjau')
    state = models.CharField('Status review/pengiriman', max_length=15, choices=STATES, default='pending')
    review_note = models.TextField('Catatan pairing', blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name='+')
    reviewed_at = models.DateTimeField(null=True)
    sent_at = models.DateTimeField('Waktu terkirim', null=True)
    due_date = models.DateField('Target tindak lanjut', null=True)
    followup = models.TextField('Tindak lanjut PIC', blank=True)
    evidence_url = models.URLField('Tautan eviden (HTTPS)', max_length=1000, blank=True)
    followup_state = models.CharField('Status tindak lanjut', max_length=15, default='open', choices=[('open','Terbuka'),('working','Dikerjakan'),('submitted','Menunggu pemeriksaan'),('closed','Ditutup pairing')])
    created_at = models.DateTimeField('Dibuat', auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        verbose_name = 'Peringatan EWS Korporat'
        verbose_name_plural = 'EWS — Peringatan dan Tindak Lanjut'
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['rule','fingerprint'], name='ews_rule_fingerprint_unique')]
        indexes = [models.Index(fields=['state','created_at'], name='ews_state_created_idx')]
    def __str__(self): return f'{self.rule} — {self.get_level_display()} — {self.get_state_display()}'

class EWSEvent(models.Model):
    alert = models.ForeignKey(EWSAlert, on_delete=models.PROTECT, related_name='events')
    action = models.CharField(max_length=40)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name='+')
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        verbose_name = 'Riwayat EWS'
        verbose_name_plural = 'EWS — Riwayat Review dan Pengiriman'
        ordering = ['-created_at']
