import json

from django.core.serializers.json import DjangoJSONEncoder

from .evidence_storage import private_evidence_storage, evidence_upload_path, validate_evidence_file
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from urllib.parse import urlparse
from django.utils.text import get_valid_filename
from pathlib import Path
from uuid import uuid4
from django.db import models, transaction
from decimal import Decimal

from core.models import TimeStampedModel
from masterdata.models import (
    OrganizationUnit,
    PeriodeLaporan,
    SkalaDampak,
    SkalaProbabilitas,
    TahunBuku,
    UnitOrganisasi,
)
from risk.models import (
    MasterSkalaDampak as RiskSkalaDampak,
    MasterSkalaProbabilitas as RiskSkalaProbabilitas,
    ItemKontrakManajemen,
    KontrakManajemen,
    ReAssessmentItem,
    ReAssessmentSummary,
    RiskMatrix,
)


def validate_https_evidence_url(value):
    parsed = urlparse(value)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValidationError("Link eviden harus menggunakan HTTPS.")
    if parsed.username or parsed.password:
        raise ValidationError("Link eviden tidak boleh memuat username atau password.")


# Nama lama dipertahankan karena migration 0018/0019 mereferensikannya.
def validate_brightbox_evidence_url(value):
    validate_https_evidence_url(value)


# Dipertahankan karena migration 0017 mereferensikan callable ini. Model aktif
# tidak lagi menggunakannya setelah evidence dipindahkan menjadi link Brightbox.
def validate_evidence_size(value):
    if value.size > 25 * 1024 * 1024:
        raise ValidationError("Ukuran setiap file eviden maksimum 25 MB.")


def monthly_report_evidence_path(instance, filename):
    report = instance.report
    year = report.periode.tanggal_mulai.year if report.periode_id else "unknown"
    month = report.periode.tanggal_mulai.month if report.periode_id else 0
    unit = get_valid_filename(
        report.reassessment.unit_bisnis.name if report.reassessment_id else "unknown"
    )
    clean_name = get_valid_filename(Path(filename).name)
    return f"laporan-risiko/{year}/{unit}/{month:02d}/report-{report.pk}/{uuid4().hex}_{clean_name}"


# Statuses whose output must show the values fixed at approval.
FROZEN_STATUSES = {"approved", "locked"}


class FrozenProfile:
    """Read-only stand-in for a ReAssessmentItem: values frozen at approval first,
    the live row only for anything that was not frozen."""

    COMPUTED = ("kode_penyebab_risiko", "pic_display")  # properties the renderers read

    def __init__(self, risk, snapshot):
        self.__dict__.update(
            _risk=risk,
            _snapshot=snapshot,
            _fields={f.attname: f for f in risk._meta.concrete_fields},
        )

    def __getattr__(self, name):
        snapshot, fields = self.__dict__["_snapshot"], self.__dict__["_fields"]
        if name in snapshot:
            value, field = snapshot[name], fields.get(name)
            return field.to_python(value) if field is not None and value is not None else value
        fk = fields.get(f"{name}_id")
        if fk is not None and f"{name}_id" in snapshot:
            pk = snapshot[f"{name}_id"]
            return fk.related_model._default_manager.filter(pk=pk).first() if pk else None
        if name.startswith("get_") and name.endswith("_display") and name[4:-8] in snapshot:
            value = snapshot[name[4:-8]]
            return lambda: dict(fields[name[4:-8]].flatchoices).get(value, value)
        return getattr(self.__dict__["_risk"], name)


class MonthlyRiskReport(TimeStampedModel):
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("submitted", "Submitted"),
        ("under_review", "Under Review"),
        ("revision", "Revision"),
        ("approved", "Approved"),
        ("locked", "Locked"),
    ]

    kode = models.CharField(
        max_length=50,
        unique=True,
        blank=True,
        null=True,
    )
    # judul = models.CharField(max_length=255)
    tahun_buku = models.ForeignKey(TahunBuku, on_delete=models.PROTECT)
    periode = models.ForeignKey(PeriodeLaporan, on_delete=models.PROTECT)
    unit = models.ForeignKey(
        UnitOrganisasi,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    kontrak_manajemen = models.ForeignKey(
        KontrakManajemen,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    reassessment = models.ForeignKey(
        ReAssessmentSummary, on_delete=models.PROTECT, related_name="monthly_reports"
    )
    versi = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default="draft")
    evidence_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        validators=[validate_https_evidence_url],
        verbose_name="Link Referensi Eviden Lama (opsional)",
        help_text="Unggah Dokumen Eviden pada tabel di bawah. Link ini hanya referensi tambahan.",
    )

    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="monthly_report_prepared",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="monthly_report_reviewed",
        null=True,
        blank=True,
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="monthly_report_approved",
        null=True,
        blank=True,
    )

    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)

    summary_km = models.TextField(null=True, blank=True)
    summary_rkm = models.TextField(null=True, blank=True)
    summary_risiko = models.TextField(null=True, blank=True)
    catatan_manajemen = models.TextField(null=True, blank=True)

    total_risiko = models.PositiveIntegerField(default=0)
    total_high = models.PositiveIntegerField(default=0)
    total_mitigasi_terlambat = models.PositiveIntegerField(default=0)
    total_selesai = models.PositiveIntegerField(default=0)

    is_aggregated_to_corporate = models.BooleanField(default=False)
    aggregated_at = models.DateTimeField(null=True, blank=True)

    is_locked = models.BooleanField(default=False)

    copied_from = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="copied_reports",
        verbose_name="Disalin dari laporan",
    )
    copied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="monthly_reports_copied",
        verbose_name="Disalin oleh",
    )
    copied_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Disalin pada",
    )

    class Meta:
        db_table = "mr_monthly_risk_report"
        unique_together = [("tahun_buku", "periode", "unit", "versi")]
        ordering = ["-tahun_buku__tahun", "periode__tanggal_mulai", "unit__kode", "-versi"]

    def __str__(self):
        return f"{self.reassessment} - {self.periode.nama_periode}"

    @property
    def display_profile_name(self):
        name = str(self.reassessment)
        if self.copied_from_id and self.copied_from.periode_id:
            source_month = self.copied_from.periode.tanggal_mulai.strftime("%B")
            month_names = {
                "January": "Januari",
                "February": "Februari",
                "March": "Maret",
                "April": "April",
                "May": "Mei",
                "June": "Juni",
                "July": "Juli",
                "August": "Agustus",
                "September": "September",
                "October": "Oktober",
                "November": "November",
                "December": "Desember",
            }
            return f"{name} (copy bulan {month_names.get(source_month, source_month)})"
        return name

    def clean(self):
        errors = {}
        if self.periode_id and self.tahun_buku_id and self.periode.tahun_buku_id != self.tahun_buku_id:
            errors["periode"] = "Periode harus berada pada tahun buku yang sama."
        if self.reassessment_id:
            if self.tahun_buku_id and self.reassessment.tahun != self.tahun_buku.tahun:
                errors["tahun_buku"] = "Tahun buku laporan harus sama dengan tahun buku reassessment."
        if self.kontrak_manajemen_id:
            if (
                self.reassessment_id
                and self.kontrak_manajemen.unit_bisnis_id != self.reassessment.unit_bisnis_id
            ):
                errors["kontrak_manajemen"] = "KM harus milik unit/bidang yang sama dengan profil risiko."
            if self.tahun_buku_id and self.kontrak_manajemen.tahun != self.tahun_buku.tahun:
                errors["kontrak_manajemen"] = "KM harus berada pada tahun buku yang sama."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # KM hanya diisi otomatis jika laporan belum memiliki KM.
        # Dengan demikian laporan historis tetap mempertahankan
        # Kontrak Manajemen yang berlaku pada periodenya.
        if self.reassessment_id and not self.kontrak_manajemen_id:
            canonical_km_id = (
                self.reassessment.kontrak_manajemen_id
            )
            if canonical_km_id:
                self.kontrak_manajemen_id = canonical_km_id
                if kwargs.get("update_fields") is not None:
                    kwargs["update_fields"] = (
                        set(kwargs["update_fields"])
                        | {"kontrak_manajemen"}
                    )

        previous_status = None
        if self.pk:
            previous_status = (
                type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            )
        super().save(*args, **kwargs)
        # approved -> locked keeps the snapshot; leaving both releases it.
        if self.status in FROZEN_STATUSES and previous_status not in FROZEN_STATUSES:
            self.freeze_profile_snapshots()
        elif previous_status in FROZEN_STATUSES and self.status not in FROZEN_STATUSES:
            self.items.update(profile_snapshot=None)

    def freeze_profile_snapshots(self):
        rows = list(self.items.select_related("risk_event__summary__unit_bisnis"))
        for row in rows:
            row.freeze_profile()
        MonthlyRiskReportItem.objects.bulk_update(rows, ["profile_snapshot"])

    def profile_items_queryset(self):
        if not self.reassessment_id:
            return ReAssessmentItem.objects.none()

        if self.periode_id:
            return self.reassessment.items_for_period(
                self.periode.tanggal_mulai,
                self.periode.tanggal_selesai,
            )

        return self.reassessment.active_items()

    def generate_items(self):
        risk_events = self.profile_items_queryset()

        for risk_event in risk_events:
            MonthlyRiskReportItem.objects.get_or_create(
                report=self,
                risk_event=risk_event,
            )


class MonthlyRiskReportItem(TimeStampedModel):
    RISK_TYPE_CHOICES = [
        ("kuantitatif", "Kuantitatif"),
        ("kualitatif", "Kualitatif"),
    ]
    TREND_CHOICES = [
        ("up", "Meningkat"),
        ("down", "Menurun"),
        ("flat", "Tetap"),
    ]

    MITIGATION_STATUS_CHOICES = [
        ("not_started", "Not Started"),
        ("on_progress", "On Progress"),
        ("done", "Done"),
        ("delayed", "Delayed"),
    ]

    EFFECTIVENESS_CHOICES = [
        ("efektif", "Efektif"),
        ("tidak_efektif", "Tidak Efektif"),
    ]
    TREATMENT_STATUS_CHOICES = [
        ("continue", "Continue"),
        ("discontinue", "Discontinue"),
    ]

    report = models.ForeignKey(
        MonthlyRiskReport, on_delete=models.CASCADE, related_name="items"
    )
    risk_event = models.ForeignKey(
        ReAssessmentItem,
        on_delete=models.PROTECT,
        related_name="monthly_report_items",
        verbose_name="Item Risiko Unit/Bidang",
    )
    km_item = models.ForeignKey(
        ItemKontrakManajemen, on_delete=models.PROTECT, null=True, blank=True
    )
    profile_snapshot = models.JSONField(null=True, blank=True, editable=False)

    def freeze_profile(self):
        risk = self.risk_event
        values = {f.attname: f.value_from_object(risk) for f in risk._meta.concrete_fields}
        values.update({name: getattr(risk, name, None) for name in FrozenProfile.COMPUTED})
        self.profile_snapshot = json.loads(json.dumps(values, cls=DjangoJSONEncoder))

    @property
    def profile(self):
        """What the report shows: the copy fixed at approval, else the live profile row."""
        if self.profile_snapshot is None or self.report.status not in FROZEN_STATUSES:
            return self.risk_event
        return FrozenProfile(self.risk_event, self.profile_snapshot)

    inherent_skala_dampak = models.ForeignKey(
        SkalaDampak, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    inherent_skala_probabilitas = models.ForeignKey(
        SkalaProbabilitas, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    inherent_level = models.PositiveSmallIntegerField(null=True, blank=True)

    residual_skala_dampak = models.ForeignKey(
        SkalaDampak, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    residual_skala_probabilitas = models.ForeignKey(
        SkalaProbabilitas, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    residual_level = models.PositiveSmallIntegerField(null=True, blank=True)
    target_residual_level = models.PositiveSmallIntegerField(null=True, blank=True)

    mitigation_progress_percent = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True
    )
    mitigation_status = models.CharField(
        max_length=30, choices=MITIGATION_STATUS_CHOICES, null=True, blank=True
    )

    jenis_risiko = models.CharField(
        max_length=20,
        choices=RISK_TYPE_CHOICES,
        null=True,
        blank=True,
        verbose_name="Jenis Risiko",
    )

    realisasi_asumsi_dampak = models.TextField(
        null=True,
        blank=True,
        verbose_name="Asumsi Perhitungan Dampak Realisasi",
    )
    realisasi_nilai_dampak = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Nilai Dampak Bulan Ini",
    )
    realisasi_skala_dampak = models.ForeignKey(
        RiskSkalaDampak,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="monthly_report_realisasi_dampak",
        verbose_name="Skala Dampak Bulan Ini",
    )
    realisasi_nilai_probabilitas = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Nilai Probabilitas Bulan Ini (%)",
    )
    realisasi_skala_probabilitas = models.ForeignKey(
        RiskSkalaProbabilitas,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="monthly_report_realisasi_probabilitas",
        verbose_name="Skala Probabilitas Bulan Ini",
    )
    realisasi_skala_dampak_kbumn = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name="Skala Dampak KBUMN"
    )
    realisasi_skala_probabilitas_kbumn = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name="Skala Probabilitas KBUMN"
    )
    realisasi_eksposur = models.DecimalField(
        max_digits=24,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Eksposur Risiko Bulan Ini",
    )
    realisasi_skor_risiko = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name="Skala Nilai Risiko Bulan Ini",
    )
    realisasi_level_risiko = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name="Level Risiko Bulan Ini",
    )
    realisasi_skala_nilai_risiko_kbumn = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name="Skala Nilai Risiko KBUMN"
    )
    realisasi_level_risiko_bumn = models.CharField(
        max_length=100, null=True, blank=True, verbose_name="Level Risiko BUMN"
    )
    realisasi_level_risiko_kbumn = models.CharField(
        max_length=100, null=True, blank=True, verbose_name="Level Risiko KBUMN"
    )
    efektivitas_perlakuan_risiko = models.CharField(
        max_length=100,
        choices=EFFECTIVENESS_CHOICES,
        null=True,
        blank=True,
        verbose_name="Efektivitas Perlakuan Risiko",
    )
    realisasi_rencana_perlakuan = models.TextField(
        null=True,
        blank=True,
        verbose_name="Realisasi Rencana Perlakuan Risiko",
    )
    realisasi_output_perlakuan = models.TextField(
        null=True,
        blank=True,
        verbose_name="Realisasi Output Perlakuan Risiko",
    )
    realisasi_biaya_perlakuan = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Realisasi Biaya Perlakuan Risiko",
    )

    # MONTHLY_PLANNED_TREATMENT_COST_V2
    rencana_biaya_perlakuan = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Rencana Biaya Perlakuan Risiko",
    )
    persentase_serapan_biaya = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Persentase Serapan Biaya",
    )
    realisasi_pic = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        verbose_name="Realisasi PIC",
    )
    realisasi_pic_organization_unit = models.ForeignKey(
        OrganizationUnit,
        on_delete=models.PROTECT,
        related_name="monthly_risk_report_items",
        null=True,
        blank=True,
        verbose_name="Realisasi PIC",
    )
    status_rencana_perlakuan = models.CharField(
        max_length=30,
        choices=TREATMENT_STATUS_CHOICES,
        null=True,
        blank=True,
        verbose_name="Status Rencana Perlakuan Risiko",
    )
    penjelasan_status_rencana = models.TextField(
        null=True,
        blank=True,
        verbose_name="Penjelasan Status Rencana Perlakuan",
    )
    progress_pelaksanaan_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Progress Pelaksanaan Bulan Ini (%)",
    )

    # ACTUAL_TREATMENT_TIMELINE_FIELDS_V1
    # Realisasi timeline III.B (Jan-Dec) disimpan terpisah dari timeline rencana
    # pada ReAssessmentItem.timeline_1..timeline_12.
    realisasi_timeline_1 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline Januari"
    )
    realisasi_timeline_2 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline Februari"
    )
    realisasi_timeline_3 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline Maret"
    )
    realisasi_timeline_4 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline April"
    )
    realisasi_timeline_5 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline Mei"
    )
    realisasi_timeline_6 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline Juni"
    )
    realisasi_timeline_7 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline Juli"
    )
    realisasi_timeline_8 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline Agustus"
    )
    realisasi_timeline_9 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline September"
    )
    realisasi_timeline_10 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline Oktober"
    )
    realisasi_timeline_11 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline November"
    )
    realisasi_timeline_12 = models.PositiveSmallIntegerField(
        default=0, verbose_name="Realisasi Timeline Desember"
    )
    realisasi_threshold_kri = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        verbose_name="Realisasi Threshold KRI Bulan Ini",
    )
    realisasi_nilai_kri = models.DecimalField(
        max_digits=24,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name="Nilai Realisasi KRI",
    )
    realisasi_kri_text = models.TextField(
        null=True,
        blank=True,
        verbose_name="Realisasi KRI Teks/Komposit",
        help_text=(
            "Digunakan bila realisasi KRI tidak dapat dinyatakan dengan "
            "satu angka, misalnya R = 101% dan I = 35%."
        ),
    )
    realisasi_threshold_kri_skor = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name="Skor Threshold KRI Bulan Ini",
    )

    trend = models.CharField(max_length=10, choices=TREND_CHOICES, null=True, blank=True)
    issue_summary = models.TextField(null=True, blank=True)
    next_action = models.TextField(null=True, blank=True)
    escalation_note = models.TextField(null=True, blank=True)

    contributes_to_corporate = models.BooleanField(default=False)
    corporate_note = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "mr_monthly_risk_report_item"
        unique_together = [("report", "risk_event")]
        ordering = ["risk_event__no_item", "risk_event__no_risiko"]

    def __str__(self):
        return f"{self.report.kode} - {self.risk_event.no_risiko}"

    def _km_matches_report_or_profile(self):
        """Accept an exact profile reference across contracts of the same unit/year."""
        if self.km_item.kontrak_id == self.report.kontrak_manajemen_id:
            return True
        if not self.risk_event_id or not self.report.reassessment_id:
            return False
        profile = self.report.reassessment
        if (
            self.risk_event.summary_id != profile.pk
            or self.risk_event.km_item_id != self.km_item_id
        ):
            return False
        contract = self.km_item.kontrak
        return (
            profile.unit_bisnis_id is not None
            and contract.unit_bisnis_id == profile.unit_bisnis_id
            and contract.tahun == profile.tahun
        )

    def clean(self):
        errors = {}
        if self.report_id and self.risk_event_id:
            if self.risk_event.summary_id != self.report.reassessment_id:
                errors["risk_event"] = "Item risiko harus berasal dari profil risiko yang sama dengan report."
        if self.km_item_id and self.report_id:
            if not self._km_matches_report_or_profile():
                errors["km_item"] = (
                    "KM item harus berasal dari kontrak laporan atau sama dengan "
                    "referensi pada profil risiko untuk unit dan tahun yang sama."
                )
        if self.residual_level and self.target_residual_level:
            if self.residual_level > self.target_residual_level and not self.escalation_note:
                errors["escalation_note"] = (
                    "Wajib isi catatan eskalasi jika residual masih di atas target residual."
                )
        if self.realisasi_nilai_probabilitas is not None:
            if self.realisasi_nilai_probabilitas < 0 or self.realisasi_nilai_probabilitas > 100:
                errors["realisasi_nilai_probabilitas"] = (
                    "Nilai probabilitas harus berada di antara 0 sampai 100."
                )
        if self.realisasi_nilai_dampak is not None and self.realisasi_nilai_dampak < 0:
            errors["realisasi_nilai_dampak"] = "Nilai dampak tidak boleh negatif."
        if self.realisasi_eksposur is not None and self.realisasi_eksposur < 0:
            errors["realisasi_eksposur"] = "Nilai eksposur risiko tidak boleh negatif."
        for field_name in (
            "realisasi_skala_dampak_kbumn",
            "realisasi_skala_probabilitas_kbumn",
        ):
            value = getattr(self, field_name)
            if value is not None and not 1 <= value <= 5:
                errors[field_name] = "Skala harus berada di antara 1 sampai 5."
        if (
            self.realisasi_skala_nilai_risiko_kbumn is not None
            and not 1 <= self.realisasi_skala_nilai_risiko_kbumn <= 25
        ):
            errors["realisasi_skala_nilai_risiko_kbumn"] = (
                "Skala nilai risiko harus berada di antara 1 sampai 25."
            )
        if (
            self.realisasi_skor_risiko is not None
            and not 1 <= self.realisasi_skor_risiko <= 25
        ):
            errors["realisasi_skor_risiko"] = (
                "Skala nilai risiko BUMN harus antara 1 sampai 25."
            )
        if self.efektivitas_perlakuan_risiko not in (
            None,
            "",
            "efektif",
            "tidak_efektif",
        ):
            errors["efektivitas_perlakuan_risiko"] = (
                "Efektivitas harus Efektif atau Tidak Efektif."
            )
        if self.persentase_serapan_biaya is not None:
            if self.persentase_serapan_biaya < 0:
                errors["persentase_serapan_biaya"] = (
                    "Persentase serapan biaya tidak boleh negatif."
                )
        if self.progress_pelaksanaan_percent is not None:
            if self.progress_pelaksanaan_percent < 0 or self.progress_pelaksanaan_percent > 100:
                errors["progress_pelaksanaan_percent"] = (
                    "Progress pelaksanaan harus berada di antara 0 sampai 100."
                )
        if (
            self.realisasi_nilai_kri is not None
            and (self.realisasi_kri_text or "").strip()
        ):
            errors["realisasi_kri_text"] = (
                "Isi salah satu saja: Nilai Realisasi KRI numerik atau "
                "Realisasi KRI Teks/Komposit."
            )

        if (
            self.realisasi_nilai_kri is not None
            and self.risk_event_id
            and self.report_id
            and self.report.status in {"draft", "revision"}
        ):
            from .kri_services import evaluate_kri_threshold

            try:
                result = evaluate_kri_threshold(
                    self.risk_event, self.realisasi_nilai_kri
                )
            except ValidationError as exc:
                errors["realisasi_nilai_kri"] = exc.messages
            else:
                self.realisasi_threshold_kri = result.status
                self.realisasi_threshold_kri_skor = result.threshold_range
        if errors:
            raise ValidationError(errors)

    @property
    def quarter(self):
        if not self.report_id or not self.report.periode_id:
            return None
        return ((self.report.periode.tanggal_mulai.month - 1) // 3) + 1

    def _get_active_matrix(self):
        if self.risk_event_id and self.risk_event.summary.risk_matrix_id:
            return self.risk_event.summary.risk_matrix
        return RiskMatrix.objects.filter(aktif=True, is_default=True).first()

    def _calculate_realisasi(self):
        # MONTHLY_COST_ABSORPTION_V2
        # Prioritas denominator:
        # 1. Rencana biaya pada laporan bulanan
        # 2. Biaya perlakuan pada master profil risiko
        #
        # Untuk data legacy tanpa denominator, angka serapan hasil import
        # tetap dipertahankan dan tidak diubah menjadi None.
        imported_absorption = self.persentase_serapan_biaya

        anggaran = self.rencana_biaya_perlakuan

        if anggaran in (None, 0, Decimal("0")) and self.risk_event_id:
            anggaran = self.risk_event.biaya_perlakuan_risiko

        if self.realisasi_biaya_perlakuan is None:
            self.persentase_serapan_biaya = None

        elif anggaran not in (None, 0, Decimal("0")):
            self.persentase_serapan_biaya = (
                self.realisasi_biaya_perlakuan
                / anggaran
                * Decimal("100")
            ).quantize(Decimal("0.01"))

        else:
            self.persentase_serapan_biaya = imported_absorption

        # Nilai eksposur, skala nilai risiko, dan level risiko pada laporan
        # bulanan mengikuti Kertas Kerja III.A (input manual atau import).
        # Jangan hitung ulang atau timpa nilainya saat item disimpan.

    def save(self, *args, **kwargs):
        if self.risk_event_id:
            canonical_risk_type = getattr(self.risk_event, "jenis_risiko", None)
            if canonical_risk_type in {"kuantitatif", "kualitatif"}:
                self.jenis_risiko = canonical_risk_type
                if kwargs.get("update_fields") is not None:
                    kwargs["update_fields"] = set(kwargs["update_fields"]) | {"jenis_risiko"}

        if self.realisasi_pic_organization_unit_id:
            self.realisasi_pic = str(self.realisasi_pic_organization_unit)
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {"realisasi_pic"}
        if (
            self.realisasi_nilai_kri is not None
            and self.risk_event_id
            and self.report_id
            and self.report.status in {"draft", "revision"}
        ):
            from .kri_services import evaluate_kri_threshold

            result = evaluate_kri_threshold(self.risk_event, self.realisasi_nilai_kri)
            self.realisasi_threshold_kri = result.status
            self.realisasi_threshold_kri_skor = result.threshold_range
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {
                    "realisasi_threshold_kri",
                    "realisasi_threshold_kri_skor",
                }
        if self.risk_event_id:
            canonical_km_item_id = self.risk_event.km_item_id
            if canonical_km_item_id and self.km_item_id != canonical_km_item_id:
                self.km_item_id = canonical_km_item_id
                if kwargs.get("update_fields") is not None:
                    kwargs["update_fields"] = set(kwargs["update_fields"]) | {"km_item"}
        if self.jenis_risiko == "kuantitatif":
            from risk.services.risk_exposure import calculate_quarterly_risk_exposure
            self.realisasi_eksposur = calculate_quarterly_risk_exposure(
                self.realisasi_nilai_dampak, self.realisasi_nilai_probabilitas
            )
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {"realisasi_eksposur"}
        from .risk_scale_auto import derive_scales
        derived_fields = derive_scales(self)
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | derived_fields
        self._calculate_realisasi()
        super().save(*args, **kwargs)


class MonthlyRiskReportKMAlignment(TimeStampedModel):
    ALIGNMENT_CHOICES = [
        ("aligned", "Aligned"),
        ("partial", "Partial"),
        ("not_aligned", "Not Aligned"),
    ]

    report_item = models.OneToOneField(
        MonthlyRiskReportItem,
        on_delete=models.CASCADE,
        related_name="km_alignment",
    )
    km_item = models.ForeignKey(
        ItemKontrakManajemen, on_delete=models.PROTECT, null=True, blank=True
    )
    alignment_status = models.CharField(
        max_length=20,
        choices=ALIGNMENT_CHOICES,
        default="partial",
    )
    alignment_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    reason = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "mr_km_alignment"

    def clean(self):
        errors = {}
        if self.km_item_id and self.report_item_id:
            if self.km_item_id != self.report_item.km_item_id:
                errors["km_item"] = "KM alignment harus mengacu pada KM item yang sama dengan report item."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.report_item_id:
            canonical_km_item_id = self.report_item.km_item_id
            if canonical_km_item_id and self.km_item_id != canonical_km_item_id:
                self.km_item_id = canonical_km_item_id
                if kwargs.get("update_fields") is not None:
                    kwargs["update_fields"] = set(kwargs["update_fields"]) | {"km_item"}
        super().save(*args, **kwargs)


class MonthlyRiskReportChange(TimeStampedModel):
    CHANGE_TYPE_PROFILE = "perubahan_profil"
    CHANGE_TYPE_ADD_ITEM = "penambahan_item"
    CHANGE_TYPE_REMOVE_ITEM = "pengurangan_item"
    CHANGE_TYPE_STRATEGY = "perubahan_strategi"

    CHANGE_TYPE_CHOICES = [
        (CHANGE_TYPE_PROFILE, "Perubahan profil risiko"),
        (CHANGE_TYPE_ADD_ITEM, "Penambahan item risiko"),
        (CHANGE_TYPE_REMOVE_ITEM, "Pengurangan item risiko"),
        (CHANGE_TYPE_STRATEGY, "Perubahan strategi risiko"),
    ]

    report = models.ForeignKey(
        MonthlyRiskReport,
        on_delete=models.CASCADE,
        related_name="changes",
    )
    jenis_perubahan = models.CharField(
        max_length=30,
        choices=CHANGE_TYPE_CHOICES,
        verbose_name="Jenis Perubahan",
    )
    peristiwa_risiko_terdampak = models.TextField(
        null=True,
        blank=True,
        verbose_name="Peristiwa Risiko yang Terdampak atas Perubahan",
    )
    penjelasan = models.TextField(
        null=True,
        blank=True,
        verbose_name="Penjelasan",
    )

    class Meta:
        db_table = "mr_monthly_risk_report_change"
        verbose_name = "Ikhtisar Perubahan Profil dan Strategi Risiko"
        verbose_name_plural = "III.D - Ikhtisar Perubahan Profil dan Strategi Risiko"
        ordering = ["id"]

    def __str__(self):
        return self.get_jenis_perubahan_display()


class MonthlyRiskReportLossEvent(TimeStampedModel):
    SOURCE_INTERNAL = "internal"
    SOURCE_EXTERNAL = "external"

    SOURCE_CHOICES = [
        (SOURCE_INTERNAL, "Internal"),
        (SOURCE_EXTERNAL, "Eksternal"),
    ]

    YES_NO_CHOICES = [
        ("ya", "Ya"),
        ("tidak", "Tidak"),
    ]

    report = models.ForeignKey(
        MonthlyRiskReport,
        on_delete=models.CASCADE,
        related_name="loss_events",
    )
    nama_kejadian = models.TextField(verbose_name="Nama Kejadian")
    identifikasi_kejadian = models.TextField(
        null=True,
        blank=True,
        verbose_name="Identifikasi Kejadian",
    )
    kategori_kejadian = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name="Kategori Kejadian",
    )
    sumber_penyebab_kejadian = models.CharField(
        max_length=20,
        choices=SOURCE_CHOICES,
        null=True,
        blank=True,
        verbose_name="Sumber Penyebab Kejadian",
    )
    penyebab_kejadian = models.TextField(
        null=True,
        blank=True,
        verbose_name="Penyebab Kejadian",
    )
    penanganan_saat_kejadian = models.TextField(
        null=True,
        blank=True,
        verbose_name="Penanganan Saat Kejadian",
    )
    deskripsi_kejadian_risk_event = models.TextField(
        null=True,
        blank=True,
        verbose_name="Deskripsi Kejadian - Risk Event",
    )
    kategori_risiko_bumn = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        verbose_name="Kategori Risiko BUMN",
    )
    kategori_risiko_t2_t3_kbumn = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        verbose_name="Kategori Risiko T2 & T3 KBUMN",
    )
    penjelasan_kerugian = models.TextField(
        null=True,
        blank=True,
        verbose_name="Penjelasan Kerugian",
    )
    nilai_kerugian = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Nilai Kerugian",
    )
    kejadian_berulang = models.CharField(
        max_length=10,
        choices=YES_NO_CHOICES,
        null=True,
        blank=True,
        verbose_name="Kejadian Berulang",
    )
    frekuensi_kejadian = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        verbose_name="Frekuensi Kejadian",
    )
    mitigasi_direncanakan = models.TextField(
        null=True,
        blank=True,
        verbose_name="Mitigasi yang Direncanakan",
    )
    realisasi_mitigasi = models.TextField(
        null=True,
        blank=True,
        verbose_name="Realisasi Mitigasi",
    )
    perbaikan_mendatang = models.TextField(
        null=True,
        blank=True,
        verbose_name="Perbaikan Mendatang",
    )
    pihak_terkait = models.TextField(
        null=True,
        blank=True,
        verbose_name="Pihak Terkait",
    )
    status_asuransi = models.CharField(
        max_length=10,
        choices=YES_NO_CHOICES,
        null=True,
        blank=True,
        verbose_name="Status Asuransi",
    )
    nilai_premi = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Nilai Premi",
    )
    nilai_klaim = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Nilai Klaim",
    )

    class Meta:
        db_table = "mr_monthly_risk_report_loss_event"
        verbose_name = "Catatan Kejadian Kerugian"
        verbose_name_plural = "III.E - Catatan Kejadian Kerugian (Loss Event Database)"
        ordering = ["id"]

    def __str__(self):
        return self.nama_kejadian[:80]


class MonthlyRiskReportSubmissionLog(models.Model):
    ACTION_CHOICES = [
        ("submit", "Submit"),
        ("review", "Review"),
        ("revise", "Revise"),
        ("approve", "Approve"),
        ("lock", "Lock"),
        ("duplicate", "Duplicate"),
        ("import", "Import Excel"),
    ]

    report = models.ForeignKey(
        MonthlyRiskReport,
        on_delete=models.CASCADE,
        related_name="submission_logs",
    )
    action = models.CharField(max_length=30, choices=ACTION_CHOICES)
    action_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action_at = models.DateTimeField(auto_now_add=True)
    note = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "mr_submission_log"
        ordering = ["-action_at"]


class MonthlyRiskReportItemPairingReview(models.Model):
    # PAIRING_DISABLE_V1
    DECISION_CHOICES = [
        ("aktif", "Belum Direview"),
        ("nonaktif", "Pairing Nonaktif"),
        ("sesuai", "Sesuai"),
        ("perlu_perbaikan", "Perlu Perbaikan"),
    ]

    item = models.ForeignKey(
        MonthlyRiskReportItem,
        on_delete=models.CASCADE,
        related_name="pairing_reviews",
        verbose_name="Risiko Laporan Bulanan",
    )
    approval_log = models.ForeignKey(
        MonthlyRiskReportSubmissionLog,
        on_delete=models.CASCADE,
        related_name="pairing_item_reviews",
        null=True,
        blank=True,
        verbose_name="Siklus Approval",
    )
    decision = models.CharField(
        max_length=30,
        choices=DECISION_CHOICES,
        verbose_name="Keputusan",
    )
    comment = models.TextField(blank=True, default="", verbose_name="Komentar Pairing")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="monthly_report_item_pairing_reviews",
        verbose_name="Direview oleh",
    )
    reviewed_at = models.DateTimeField(auto_now=True, verbose_name="Waktu Review")

    class Meta:
        db_table = "mr_item_pairing_review"
        ordering = ["item__risk_event__no_item", "item_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["item", "approval_log"],
                name="uniq_pairing_review_item_approval_cycle",
            )
        ]

    def __str__(self):
        return f"{self.item} - {self.get_decision_display()}"


class MonthlyRiskReportEvidence(TimeStampedModel):
    report = models.ForeignKey(
        MonthlyRiskReport,
        on_delete=models.PROTECT,
        related_name="evidences",
        verbose_name="Laporan Risiko Bulanan",
    )
    title = models.CharField(max_length=255, verbose_name="Judul Eviden")
    description = models.TextField(blank=True, default="", verbose_name="Keterangan")
    document = models.FileField(
        upload_to=evidence_upload_path, storage=private_evidence_storage,
        validators=[validate_evidence_file], blank=True, default="",
        verbose_name="Upload dokumen (maks. 20 MB)",
    )
    original_filename = models.CharField(max_length=255, blank=True, default="", editable=False)
    sha256 = models.CharField(max_length=64, blank=True, default="", editable=False)
    file_size = models.PositiveBigIntegerField(default=0, editable=False)
    version = models.PositiveIntegerField(default=1, editable=False)
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="new_versions",
        verbose_name="Versi sebelumnya (opsional)",
    )
    report_item = models.ForeignKey(
        MonthlyRiskReportItem, null=True, blank=True, on_delete=models.PROTECT,
        related_name="evidence_documents", verbose_name="Risiko/perlakuan terkait (opsional)",
    )
    external_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        validators=[validate_https_evidence_url],
        verbose_name="Link Eviden",
        help_text="Referensi tambahan; tidak menggantikan dokumen eviden tersimpan.",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="monthly_report_evidences_uploaded",
        verbose_name="Diunggah oleh",
    )

    class Meta:
        db_table = "mr_monthly_report_evidence"
        ordering = ("created_at", "id")
        verbose_name = "Eviden Laporan Risiko"
        verbose_name_plural = "Eviden Laporan Risiko"

    def clean(self):
        super().clean()
        if not self.document and not self.external_url:
            raise ValidationError("Unggah dokumen atau isi referensi link lama.")
        if self.report_item_id and self.report_item.report_id != self.report_id:
            raise ValidationError("Risiko eviden harus berasal dari laporan yang sama.")
        if self.supersedes_id:
            if self.supersedes.report_id != self.report_id or not self.supersedes.document:
                raise ValidationError("Versi sebelumnya harus berupa dokumen dalam laporan yang sama.")
            if not self.document:
                raise ValidationError("Versi pengganti wajib memiliki dokumen.")

    def save(self, *args, **kwargs):
        import hashlib
        from pathlib import Path
        from django.db import transaction
        with transaction.atomic():
            report = MonthlyRiskReport.objects.select_for_update().get(pk=self.report_id)
            if self.pk:
                previous = type(self).objects.get(pk=self.pk)
                if any(getattr(self, f.attname) != getattr(previous, f.attname)
                       for f in self._meta.concrete_fields
                       if f.name not in {"created_at", "updated_at", "document"}):
                    raise ValidationError("Eviden arsip tidak dapat diubah; tambahkan versi baru.")
                if self.document.name != previous.document.name or not self.document._committed:
                    raise ValidationError("File arsip tidak dapat ditimpa; unggah versi baru.")
                return
            if report.status not in {"draft", "revision"}:
                raise ValidationError("Upload eviden hanya diperbolehkan saat Draft atau Revisi.")
            self.clean()
            if self.supersedes_id:
                if type(self).objects.filter(supersedes_id=self.supersedes_id).exists():
                    raise ValidationError("Versi ini sudah digantikan. Pilih versi terakhir.")
                self.version = self.supersedes.version + 1
            if self.document:
                validate_evidence_file(self.document)
                self.original_filename = Path(self.document.name.replace("\\", "/")).name[:255]
                digest = hashlib.sha256()
                self.document.seek(0)
                for chunk in self.document.chunks():
                    digest.update(chunk)
                self.document.seek(0)
                self.sha256 = digest.hexdigest()
                self.file_size = self.document.size
            super().save(*args, **kwargs)

    def delete(self, *args, actor=None, **kwargs):
        from django.core.exceptions import PermissionDenied, ValidationError
        from django.db import transaction
        from django.contrib.admin.models import LogEntry, DELETION
        from django.contrib.contenttypes.models import ContentType
        import json

        if not actor or not actor.is_active or not actor.is_staff:
            raise PermissionDenied("Penghapusan memerlukan pengguna berwenang.")

        with transaction.atomic():
            report = MonthlyRiskReport.objects.select_for_update().get(
                pk=self.report_id
            )
            current = type(self).objects.select_for_update().get(pk=self.pk)
            if report.is_locked or report.status not in {"draft", "revision"}:
                raise ValidationError(
                    "Eviden hanya dapat dihapus saat Draft/Revisi."
                )
            if not (
                actor.is_superuser or current.uploaded_by_id == actor.pk
            ):
                raise PermissionDenied("Anda hanya dapat menghapus eviden sendiri.")
            if current.new_versions.exists():
                raise ValidationError(
                    "Eviden sudah menjadi referensi versi lain dan tidak dapat dihapus."
                )

            LogEntry.objects.create(
                user_id=actor.pk,
                content_type=ContentType.objects.get_for_model(type(self)),
                object_id=str(current.pk),
                object_repr=str(current)[:200],
                action_flag=DELETION,
                change_message=json.dumps({
                    "action": "delete_draft_evidence",
                    "report_id": report.pk,
                    "title": current.title,
                    "document": current.document.name,
                    "sha256": current.sha256,
                    "external_url": current.external_url,
                }),
            )
            # Hapus catatan aktif; file arsip tidak dihapus dari storage.
            return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.report} - {self.title}"


def import_upload_path(instance, filename):
    # Random name with no user-controlled part; stored outside MEDIA_ROOT.
    return f"imports/report_{instance.report_id}/{uuid4().hex}.xlsx"


class MonthlyRiskReportImportBatch(TimeStampedModel):
    STATUS_ANALYZING = "analyzing"
    STATUS_REVIEW = "review"
    STATUS_IMPORTED = "imported"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = (
        (STATUS_ANALYZING, "Sedang dianalisis"),
        (STATUS_REVIEW, "Menunggu konfirmasi"),
        (STATUS_IMPORTED, "Sudah diimpor"),
        (STATUS_FAILED, "Gagal"),
    )

    report = models.ForeignKey(
        MonthlyRiskReport,
        on_delete=models.CASCADE,
        related_name="import_batches",
    )
    source_file = models.FileField(
        upload_to=import_upload_path,
        storage=private_evidence_storage,  # url() raises, files 0600, dirs 0700
        validators=[FileExtensionValidator(["xlsx"])],
        verbose_name="File Excel",
    )
    original_filename = models.CharField(max_length=255)
    file_sha256 = models.CharField(max_length=64)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_ANALYZING,
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="monthly_report_imports_uploaded",
    )
    analyzed_at = models.DateTimeField(null=True, blank=True)
    imported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="monthly_report_imports_applied",
        null=True,
        blank=True,
    )
    imported_at = models.DateTimeField(null=True, blank=True)
    ai_used = models.BooleanField(default=False)
    ai_summary = models.TextField(blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    parser_version = models.PositiveSmallIntegerField(default=1)
    target_fingerprint = models.CharField(max_length=64, blank=True, default="")
    analysis_summary = models.JSONField(default=dict, blank=True)
    blocking_reason = models.TextField(blank=True, default="")

    def discard_source_file(self):
        """Delete the stored workbook once the batch is imported, failed or superseded.

        Deferred to commit so a rolled-back apply keeps the file for re-analysis.
        """
        transaction.on_commit(self._discard_source_file_now)

    def _discard_source_file_now(self):
        self.refresh_from_db(fields=["source_file"])
        if self.source_file:
            self.source_file.delete(save=False)
            self.save(update_fields=["source_file", "updated_at"])

    class Meta:
        db_table = "mr_import_batch"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.report} - {self.original_filename}"


class MonthlyRiskReportImportRow(TimeStampedModel):
    LEVEL_GREEN = "green"
    LEVEL_YELLOW = "yellow"
    LEVEL_RED = "red"
    LEVEL_CHOICES = (
        (LEVEL_GREEN, "Siap diimpor"),
        (LEVEL_YELLOW, "Perlu konfirmasi"),
        (LEVEL_RED, "Tidak dapat diimpor"),
    )
    DECISION_PENDING = "pending"
    DECISION_IMPORT = "import"
    DECISION_SKIP = "skip"
    DECISION_CHOICES = (
        (DECISION_PENDING, "Belum diputuskan"),
        (DECISION_IMPORT, "Import"),
        (DECISION_SKIP, "Abaikan"),
    )

    batch = models.ForeignKey(
        MonthlyRiskReportImportBatch,
        on_delete=models.CASCADE,
        related_name="rows",
    )
    source_reference = models.CharField(max_length=100)
    risk_code = models.CharField(max_length=100, blank=True, default="")
    risk_event_text = models.TextField(blank=True, default="")
    matched_report_item = models.ForeignKey(
        MonthlyRiskReportItem,
        on_delete=models.CASCADE,
        related_name="import_rows",
        null=True,
        blank=True,
    )
    match_method = models.CharField(max_length=30, blank=True, default="")
    confidence = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    validation_level = models.CharField(max_length=10, choices=LEVEL_CHOICES)
    issues = models.JSONField(default=list, blank=True)
    raw_data = models.JSONField(default=dict, blank=True)
    proposed_data = models.JSONField(default=dict, blank=True)
    previous_data = models.JSONField(default=dict, blank=True)
    applied_data = models.JSONField(default=dict, blank=True)
    user_decision = models.CharField(
        max_length=10,
        choices=DECISION_CHOICES,
        default=DECISION_PENDING,
    )
    user_note = models.TextField(blank=True, default="")
    ai_analysis = models.TextField(blank=True, default="")

    class Meta:
        db_table = "mr_import_row"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=("batch", "source_reference"),
                name="uniq_monthly_report_import_row",
            )
        ]

    def __str__(self):
        return f"{self.batch_id} - {self.source_reference}"


# NAS_EVIDENCE_V1
from .nas_models import NASEvidenceLocation, NASEvidence, NASEvidenceReview
