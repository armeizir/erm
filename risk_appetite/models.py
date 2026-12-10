from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class RiskAppetiteStatement(models.Model):
    code = models.CharField("Kode RAS", max_length=60, unique=True)
    owner = models.ForeignKey("auth.Group", on_delete=models.PROTECT, verbose_name="Unit risk owner")

    def __str__(self):
        return self.code


class RiskAppetiteVersion(models.Model):
    statement = models.ForeignKey(RiskAppetiteStatement, on_delete=models.PROTECT, related_name="versions")
    number = models.PositiveIntegerField()
    year = models.PositiveSmallIntegerField("Tahun")
    start = models.DateField("Berlaku mulai")
    end = models.DateField("Berlaku sampai")
    objective = models.TextField("Sasaran strategis")
    category = models.ForeignKey("risk.KategoriRisiko", on_delete=models.PROTECT)
    policy = models.TextField("Pernyataan selera risiko")
    classification = models.CharField("Klasifikasi appetite", max_length=100)
    rationale = models.TextField("Dasar penetapan")
    document = models.ForeignKey("smt.Document", on_delete=models.PROTECT)
    document_revision = models.CharField("Referensi revisi SMT", max_length=120)
    status = models.CharField(max_length=16, default="Draft", editable=False)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        unique_together = [("statement", "number")]
        constraints = [models.UniqueConstraint(fields=["statement"], condition=models.Q(status="Effective"), name="raf_one_effective")]
        permissions = [("review_policy", "Review RAF"), ("approve_policy", "Sahkan RAF")]

    def clean(self):
        if self.start and self.end and self.start > self.end:
            raise ValidationError({"end": "Tanggal akhir mendahului tanggal mulai."})
        if self.start and self.year and self.start.year != self.year:
            raise ValidationError({"year": "Tahun harus sesuai awal periode."})

    def __str__(self):
        return f"{self.statement} v{self.number}"


def choices(values):
    return [(value, value) for value in values.split()]


class RiskAppetiteBoundary(models.Model):
    version = models.ForeignKey(RiskAppetiteVersion, on_delete=models.CASCADE, related_name="boundaries")
    kind = models.CharField("Jenis batas", max_length=16, choices=choices("Capacity Appetite Tolerance Limit"))
    measure = models.CharField("Jenis pengukuran", max_length=32, choices=choices("Probabilitas Kerugian Skor Operasional"))
    value = models.DecimalField("Nilai", max_digits=28, decimal_places=6)
    unit = models.CharField("Satuan", max_length=50)
    horizon = models.CharField("Horizon", max_length=100)
    direction = models.CharField("Arah risiko", max_length=12, choices=choices("Naik Turun"))
    operator = models.CharField("Operator", max_length=2, choices=choices("< <= = >= >"))
    source = models.CharField("Sumber data", max_length=255)

    def clean(self):
        if self.measure == "Probabilitas":
            if self.unit != "%":
                raise ValidationError({"unit": "Gunakan % untuk probabilitas."})
            if self.value is not None and not 0 <= self.value <= 100:
                raise ValidationError({"value": "Probabilitas harus antara 0 dan 100."})


class RiskAppetiteMapping(models.Model):
    version = models.ForeignKey(RiskAppetiteVersion, on_delete=models.CASCADE, related_name="mappings")
    risk = models.ForeignKey("risk.ProfilRisikoKorporatItem", on_delete=models.PROTECT)
    metric = models.ForeignKey("corporate_risk.RiskMetric", on_delete=models.PROTECT, null=True, blank=True)

    kri = models.ForeignKey("risk.ProfilRisikoKorporatSumber", on_delete=models.PROTECT, null=True, blank=True, verbose_name="Sumber KRI / reassessment")

    def clean(self):
        if self.kri_id and self.kri.risiko_korporat_id != self.risk_id:
            raise ValidationError({"kri": "Sumber KRI harus terkait dengan risiko."})
        if self.metric_id and self.metric.corporate_risk_item_id != self.risk_id:
            raise ValidationError({"metric": "Metrik harus terkait dengan risiko yang dipilih."})


class RiskAppetiteEvaluation(models.Model):
    boundary = models.ForeignKey(RiskAppetiteBoundary, on_delete=models.PROTECT)
    period = models.DateField()
    observed = models.DecimalField(max_digits=28, decimal_places=6, null=True, blank=True)


class RiskAppetiteApproval(models.Model):
    version = models.ForeignKey(RiskAppetiteVersion, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=30)
    snapshot = models.JSONField()


class RiskAppetiteBinding(models.Model):
    """Explicit source selection, never a derived breach or a threshold change."""
    boundary = models.ForeignKey(RiskAppetiteBoundary, on_delete=models.PROTECT, related_name='bindings')
    mapping = models.ForeignKey(RiskAppetiteMapping, on_delete=models.PROTECT, related_name='bindings')
    source_kind = models.CharField('Sumber aktual', max_length=20, choices=[
        ('metric_actual', 'Histori aktual Risk Metric'), ('mrr_kri', 'KRI laporan bulanan (MRR)')])
    rationale = models.TextField('Alasan pengikatan', max_length=2000)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['boundary', 'mapping'], name='raf_binding_boundary_mapping_uniq'),
                       models.CheckConstraint(condition=models.Q(source_kind__in=['metric_actual', 'mrr_kri']), name='raf_binding_valid_source')]

    def clean(self):
        super().clean()
        if not self.boundary_id or not self.mapping_id:
            return
        from .binding_services import validate_binding
        validate_binding(self)

    def __str__(self):
        return f'Boundary #{self.boundary_id} / mapping #{self.mapping_id} ({self.get_source_kind_display()})'


class ImmutableQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Catatan RAF bersifat immutable.')

    def delete(self):
        raise ValidationError('Catatan RAF tidak boleh dihapus.')

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError('Catatan RAF bersifat immutable.')


class ImmutableRecord(models.Model):
    objects = ImmutableQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Catatan RAF bersifat immutable.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Catatan RAF tidak boleh dihapus.')


class RiskAppetiteAuthorization(ImmutableRecord):
    """A scoped request; approval/revocation is recorded as append-only events."""
    kind = models.CharField(max_length=20, choices=[('corporate_policy', 'Kebijakan korporat'),
                                                   ('cross_unit', 'Indikator lintas unit')])
    owner = models.ForeignKey('auth.Group', on_delete=models.PROTECT, related_name='raf_authorizations')
    provider = models.ForeignKey('auth.Group', on_delete=models.PROTECT, null=True, blank=True,
                                 related_name='raf_provided_authorizations')
    source = models.ForeignKey('risk.ProfilRisikoKorporatSumber', on_delete=models.PROTECT, null=True, blank=True)
    document = models.ForeignKey('smt.Document', on_delete=models.PROTECT)
    document_revision = models.CharField(max_length=120)
    document_fingerprint = models.CharField(max_length=64, editable=False)
    source_fingerprint = models.CharField(max_length=64, blank=True, default="", editable=False)
    start = models.DateField()
    end = models.DateField()
    evidence = models.TextField(max_length=2000)
    rationale = models.TextField(max_length=2000)
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        permissions = [('approve_authorization', 'Sahkan otorisasi RAF'),
                       ('approve_corporate_authorization', 'Sahkan cakupan kebijakan korporat RAF'),
                       ('revoke_authorization', 'Cabut otorisasi RAF')]
        constraints = [
            models.CheckConstraint(condition=models.Q(end__gte=models.F('start')), name='raf_auth_dates'),
            models.CheckConstraint(condition=(
                models.Q(kind='corporate_policy', provider__isnull=True, source__isnull=True) |
                (models.Q(kind='cross_unit', provider__isnull=False, source__isnull=False) &
                 ~models.Q(owner=models.F('provider')))), name='raf_auth_scope'),
        ]


class RiskAppetiteAuthorizationEvent(ImmutableRecord):
    authorization = models.ForeignKey(RiskAppetiteAuthorization, on_delete=models.PROTECT, related_name='events')
    action = models.CharField(max_length=20, choices=[('Requested', 'Diajukan'), ('OwnerApproved', 'Disetujui owner'),
                                                    ('ProviderApproved', 'Disetujui penyedia'), ('Revoked', 'Dicabut')])
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    evidence = models.TextField(max_length=2000)
    created = models.DateTimeField(auto_now_add=True)
    snapshot = models.JSONField()

    class Meta:
        ordering = ['pk']
        constraints = [models.UniqueConstraint(fields=['authorization', 'action'], name='raf_auth_event_unique'),
                       models.CheckConstraint(condition=models.Q(action__in=[
                           'Requested', 'OwnerApproved', 'ProviderApproved', 'Revoked']), name='raf_auth_event_action')]


class RiskAppetiteSnapshot(ImmutableRecord):
    version = models.ForeignKey(RiskAppetiteVersion, on_delete=models.PROTECT, related_name='evaluation_snapshots')
    period = models.DateField()
    created = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    payload = models.JSONField()
    digest = models.CharField(max_length=64)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['version', 'period'], name='raf_snapshot_period_unique')]


class RiskAppetiteAlert(ImmutableRecord):
    """In-app RAF evidence; deliberately independent of EWS delivery queues."""
    snapshot = models.ForeignKey(RiskAppetiteSnapshot, on_delete=models.PROTECT, related_name='alerts')
    mapping_id = models.PositiveBigIntegerField()
    source_kind = models.CharField(max_length=20)
    level = models.CharField(max_length=16)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['snapshot', 'mapping_id', 'source_kind'], name='raf_alert_source_unique'),
            models.CheckConstraint(condition=models.Q(level__in=['WARNING', 'BREACH', 'NO DATA', 'INCOMPLETE']), name='raf_alert_level'),
            models.CheckConstraint(condition=models.Q(source_kind__in=['metric_actual', 'mrr_kri']), name='raf_alert_source'),
        ]
        permissions = [('manage_alert', 'Catat tindak lanjut RAF'), ('close_alert', 'Verifikasi penutupan RAF')]


class RiskAppetiteAlertEvent(ImmutableRecord):
    alert = models.ForeignKey(RiskAppetiteAlert, on_delete=models.PROTECT, related_name='events')
    sequence = models.PositiveIntegerField()
    action = models.CharField(max_length=16, choices=[(v, v) for v in
        ('acknowledged', 'working', 'submitted', 'closed', 'reopened')])
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    note = models.TextField(max_length=2000)
    evidence = models.TextField(max_length=2000, blank=True)
    due_date = models.DateField(null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sequence']
        constraints = [
            models.UniqueConstraint(fields=['alert', 'sequence'], name='raf_alert_event_sequence'),
            models.CheckConstraint(condition=models.Q(sequence__gte=1), name='raf_alert_positive_sequence'),
            models.CheckConstraint(condition=models.Q(action__in=[
                'acknowledged', 'working', 'submitted', 'closed', 'reopened']), name='raf_alert_action'),
        ]


class RiskAppetitePrediction(ImmutableRecord):
    snapshot = models.ForeignKey(RiskAppetiteSnapshot, on_delete=models.PROTECT, related_name='predictions')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created = models.DateTimeField(auto_now_add=True)
    payload = models.JSONField()
    digest = models.CharField(max_length=64)
