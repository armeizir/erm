from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.conf import settings
from core.models import TimeStampedModel
from masterdata.models import PeriodeLaporan
from risk.models import ProfilRisikoKorporatItem

# C12 (R1-N03, R3-N01): every sample is kept in the result and the run holds the admin transaction,
# so trials and horizon have an upper bound. Production used at most 10,000 trials and 9 periods.
MAX_MONTE_CARLO_TRIALS = 100_000
MAX_TRIALS_VALIDATOR = MaxValueValidator(MAX_MONTE_CARLO_TRIALS, "Monte Carlo Trials maksimal 100,000.")


class MonteCarloKorporatConfig(TimeStampedModel):
    DIRECTION_CHOICES = [
        ("lower", "Semakin rendah semakin baik"),
        ("higher", "Semakin tinggi semakin baik"),
    ]

    DISTRIBUTION_CHOICES = [
        ("normal", "Distribusi Normal (Gaussian)"),
        ("lognormal", "Lognormal"),
        ("triangular", "Triangular"),
        ("uniform", "Uniform"),
        ("beta", "Beta"),
        ("gamma", "Gamma"),
        ("weibull", "Weibull"),
        ("empirical", "Empirical Distribution"),
    ]

    corporate_risk_item = models.OneToOneField(
        ProfilRisikoKorporatItem,
        on_delete=models.CASCADE,
        related_name="monte_carlo_config",
    )

    metric_name = models.CharField(max_length=100)
    metric_unit = models.CharField(max_length=50, null=True, blank=True)

    direction = models.CharField(
        max_length=10,
        choices=DIRECTION_CHOICES,
        default="lower",
    )

    distribution_type = models.CharField(
        max_length=20,
        choices=DISTRIBUTION_CHOICES,
        default="normal",
    )

    n_simulations = models.PositiveIntegerField(default=10000, validators=[MAX_TRIALS_VALIDATOR])
    minimum_history_points = models.PositiveIntegerField(default=2)

    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "cr_mc_config"

    def __str__(self):
        return f"{self.corporate_risk_item} - {self.metric_name}"


class MonteCarloKorporatHistory(TimeStampedModel):
    corporate_risk_item = models.ForeignKey(
        ProfilRisikoKorporatItem,
        on_delete=models.CASCADE,
        related_name="mc_histories",
    )

    periode = models.ForeignKey(PeriodeLaporan, on_delete=models.PROTECT)
    tanggal_data = models.DateField()

    metric_name = models.CharField(max_length=100)
    metric_value = models.DecimalField(max_digits=18, decimal_places=4)

    target_value = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        null=True,
        blank=True,
    )

    class Meta:
        db_table = "cr_mc_history"
        ordering = ["tanggal_data"]


class MonteCarloKorporatResult(TimeStampedModel):
    corporate_risk_item = models.ForeignKey(
        ProfilRisikoKorporatItem,
        on_delete=models.CASCADE,
        related_name="mc_results",
    )

    forecast_periode = models.ForeignKey(PeriodeLaporan, on_delete=models.PROTECT)

    metric_name = models.CharField(max_length=100)

    mean_value = models.DecimalField(max_digits=18, decimal_places=4, null=True)
    p50_value = models.DecimalField(max_digits=18, decimal_places=4, null=True)
    p80_value = models.DecimalField(max_digits=18, decimal_places=4, null=True)
    p90_value = models.DecimalField(max_digits=18, decimal_places=4, null=True)
    min_value = models.DecimalField(max_digits=18, decimal_places=4, null=True)
    max_value = models.DecimalField(max_digits=18, decimal_places=4, null=True)

    probability_meet_target = models.DecimalField(max_digits=6, decimal_places=2, null=True)

    target_value = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    forecast_total = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    target_gap = models.DecimalField(max_digits=24, decimal_places=4, default=0)
    average_selling_price = models.DecimalField(max_digits=24, decimal_places=4, default=0)
    potential_loss = models.DecimalField(max_digits=24, decimal_places=4, default=0)
    probability_achieve_target = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    probability_not_achieve_target = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    target_status = models.CharField(max_length=30, blank=True, default="")
    risk_status = models.CharField(max_length=30, blank=True, default="")
    worst_case_value = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    baseline_value = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    best_case_value = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    var_95 = models.DecimalField(max_digits=24, decimal_places=4, default=0)
    requires_mitigation = models.BooleanField(default=False)
    status_hasil = models.CharField(max_length=20, null=True, blank=True)

    history_snapshot = models.JSONField(default=list, blank=True)
    simulation_snapshot = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = "cr_mc_result"

    def __str__(self):
        return f"{self.corporate_risk_item} - Forecast"

class AIInsightKorporat(TimeStampedModel):
    corporate_risk_item = models.ForeignKey(
        ProfilRisikoKorporatItem,
        on_delete=models.CASCADE,
        related_name="ai_insights",
    )
    monte_carlo_result = models.ForeignKey(
        "corporate_risk.MonteCarloKorporatResult",
        on_delete=models.CASCADE,
        related_name="ai_insights",
        null=True,
        blank=True,
    )

    executive_summary = models.TextField(null=True, blank=True)
    key_drivers = models.JSONField(default=list, blank=True)
    recommended_actions = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = "cr_ai_insight_korporat"
        ordering = ["-created_at"]

    def __str__(self):
        return f"AI Insight - {self.corporate_risk_item}"

class RiskMetric(models.Model):
    DIRECTION_INCREASE = "increase"
    DIRECTION_DECREASE = "decrease"

    AGGREGATION_SUM = "sum"
    AGGREGATION_RATE = "rate"
    AGGREGATION_RATIO = "ratio"

    AGGREGATION_CHOICES = (
        (AGGREGATION_SUM, "SUM - dijumlahkan antar periode"),
        (AGGREGATION_RATE, "RATE - nilai tingkat/rate, tidak dijumlahkan"),
        (AGGREGATION_RATIO, "RATIO - hasil pembagian numerator/denominator"),
    )

    DIRECTION_CHOICES = (
        (DIRECTION_INCREASE, "Semakin besar semakin berisiko"),
        (DIRECTION_DECREASE, "Semakin kecil semakin berisiko"),
    )

    corporate_risk_item = models.ForeignKey(
        "risk.ProfilRisikoKorporatItem",
        on_delete=models.CASCADE,
        related_name="risk_metrics",
        verbose_name="Item Risiko Korporat",
    )
    name = models.CharField(
        max_length=255,
        verbose_name="Nama Metric",
    )
    unit = models.CharField(
        max_length=50,
        blank=True,
        default="",
        verbose_name="Satuan",
    )
    aggregation_type = models.CharField(
        max_length=20,
        choices=AGGREGATION_CHOICES,
        default=AGGREGATION_SUM,
        verbose_name="Semantik Agregasi",
        help_text=(
            "SUM untuk volume/nilai tahunan yang dijumlahkan per bulan. "
            "RATE/RATIO tidak boleh dijumlahkan antar bulan."
        ),
    )
    ratio_numerator_metric = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ratio_numerator_for",
        verbose_name="Metric Pembilang Ratio",
        help_text="Wajib untuk aggregation RATIO. Dapat menunjuk metric pada risiko korporat lain.",
    )
    ratio_denominator_metric = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ratio_denominator_for",
        verbose_name="Metric Penyebut Ratio",
        help_text="Wajib untuk aggregation RATIO. Nilai ratio = pembilang / penyebut.",
    )
    direction = models.CharField(
        max_length=20,
        choices=DIRECTION_CHOICES,
        default=DIRECTION_INCREASE,
        verbose_name="Arah Risiko",
    )
    weight = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=1,
        verbose_name="Bobot",
        help_text="Bobot untuk perhitungan composite risk score. Contoh: 0.50, 0.30, 0.20",
    )
    threshold = models.FloatField(
        default=1,
        verbose_name="Threshold Risiko",
        help_text="Nilai batas risiko (untuk normalisasi ke 0–100)"
    )
    is_target_metric = models.BooleanField(
        default=False,
        verbose_name="Metric Target Utama",
        help_text="Aktifkan untuk metric utama yang dihitung terhadap target RKAP.",
    )
    rkap_item = models.ForeignKey(
        "risk.RKAPItem",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="risk_metrics",
        verbose_name="Sumber Target RKAP",
        help_text="Pilih item RKAP agar target otomatis diambil dari tabel RKAP.",
    )
    target_value = models.DecimalField(
        max_digits=24,
        decimal_places=4,
        blank=True,
        null=True,
        verbose_name="Target RKAP Override",
        help_text="Opsional. Jika kosong, sistem memakai target dari Sumber Target RKAP, lalu target histori terakhir.",
    )
    average_selling_price = models.DecimalField(
        max_digits=24,
        decimal_places=4,
        default=0,
        verbose_name="Harga Jual Rata-rata",
        help_text="Digunakan untuk menghitung potential loss = gap x harga jual rata-rata.",
    )
    risk_appetite_threshold = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=20,
        verbose_name="Risk Appetite Probabilitas Tidak Tercapai (%)",
    )
    risk_appetite_value = models.DecimalField(
        max_digits=24,
        decimal_places=4,
        blank=True,
        null=True,
        verbose_name="Risk Appetite Nilai Kerugian",
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Aktif",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Dibuat pada",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="Diubah pada",
    )
    

    class Meta:
        verbose_name = "Risk Metric"
        verbose_name_plural = "Risk Metrics"
        ordering = ("corporate_risk_item", "name")
        unique_together = ("corporate_risk_item", "name")

    def __str__(self):
        return f"{self.corporate_risk_item} - {self.name}"

    @property
    def effective_target_value(self):
        if self.rkap_item_id and self.rkap_item and self.rkap_item.target is not None:
            return self.rkap_item.target
        return self.target_value

    def clean(self):
        errors = {}
        if self.target_value is not None and self.target_value < 0:
            errors["target_value"] = ("Target RKAP tidak boleh lebih kecil dari 0. ""Nilai 0 diperbolehkan untuk metric zero tolerance.")
        if self.average_selling_price is not None and self.average_selling_price < 0:
            errors["average_selling_price"] = "Harga jual rata-rata tidak boleh negatif."
        if self.risk_appetite_threshold is not None and not (0 <= self.risk_appetite_threshold <= 100):
            errors["risk_appetite_threshold"] = "Risk appetite probabilitas harus berada antara 0 sampai 100."
        if self.risk_appetite_value is not None and self.risk_appetite_value < 0:
            errors["risk_appetite_value"] = "Risk appetite nilai kerugian tidak boleh negatif."
        if self.aggregation_type == self.AGGREGATION_RATIO:
            if not self.ratio_numerator_metric_id:
                errors["ratio_numerator_metric"] = "Metric pembilang wajib untuk aggregation RATIO."
            if not self.ratio_denominator_metric_id:
                errors["ratio_denominator_metric"] = "Metric penyebut wajib untuk aggregation RATIO."
            if (
                self.ratio_numerator_metric_id
                and self.ratio_denominator_metric_id
                and self.ratio_numerator_metric_id == self.ratio_denominator_metric_id
            ):
                errors["ratio_denominator_metric"] = "Pembilang dan penyebut RATIO tidak boleh metric yang sama."
            if self.pk and self.ratio_numerator_metric_id == self.pk:
                errors["ratio_numerator_metric"] = "Metric RATIO tidak boleh memakai dirinya sendiri sebagai pembilang."
            if self.pk and self.ratio_denominator_metric_id == self.pk:
                errors["ratio_denominator_metric"] = "Metric RATIO tidak boleh memakai dirinya sendiri sebagai penyebut."
        elif self.ratio_numerator_metric_id or self.ratio_denominator_metric_id:
            errors["aggregation_type"] = "Relasi pembilang/penyebut hanya digunakan untuk aggregation RATIO."
        if errors:
            raise ValidationError(errors)
    

class MonteCarloMetricHistory(models.Model):
    STATUS_UNUPDATED = "unupdated"
    STATUS_UPDATED = "updated"
    STATUS_VERIFIED = "verified"
    STATUS_CHOICES = (
        (STATUS_UNUPDATED, "Belum diperbarui"),
        (STATUS_UPDATED, "Sudah diperbarui"),
        (STATUS_VERIFIED, "Terverifikasi"),
    )
    metric = models.ForeignKey(
        "corporate_risk.RiskMetric",
        on_delete=models.CASCADE,
        related_name="metric_histories",
        verbose_name="Risk Metric",
    )
    periode = models.ForeignKey(
        "masterdata.PeriodeLaporan",
        on_delete=models.PROTECT,
        verbose_name="Periode",
    )
    tanggal_data = models.DateField(
        verbose_name="Tanggal Data",
    )
    metric_value = models.DecimalField(
        max_digits=24,
        decimal_places=4,
        verbose_name="Nilai Aktual",
    )
    target_value = models.DecimalField(
        max_digits=24,
        decimal_places=4,
        blank=True,
        null=True,
        verbose_name="Target",
    )
    keterangan = models.TextField(
        blank=True,
        default="",
        verbose_name="Keterangan",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_UPDATED,
        verbose_name="Status Data",
    )
    copied_from = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        related_name="copied_history",
        null=True,
        blank=True,
        verbose_name="Sumber Salinan",
    )
    copied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="metric_histories_copied",
        null=True,
        blank=True,
        verbose_name="Disalin oleh",
    )
    copied_at = models.DateTimeField(null=True, blank=True, verbose_name="Disalin pada")
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assigned_metric_histories",
        null=True,
        blank=True,
        verbose_name="User Pengisi Data",
    )
    notification_sent_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Notifikasi Terakhir"
    )
    notification_count = models.PositiveIntegerField(default=0, verbose_name="Jumlah Notifikasi")
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="completed_metric_histories",
        null=True,
        blank=True,
        verbose_name="Diisi oleh",
    )
    completed_at = models.DateTimeField(null=True, blank=True, verbose_name="Diisi pada")
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Dibuat pada",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="Diubah pada",
    )

    class Meta:
        verbose_name = "Monte Carlo Metric History"
        verbose_name_plural = "Monte Carlo Metric Histories"
        ordering = ("metric", "tanggal_data")
        unique_together = ("metric", "periode")

    def __str__(self):
        return f"{self.metric} - {self.periode} = {self.metric_value}"


class MonteCarloForecastAssumption(models.Model):
    SOURCE_CRYSTAL_BALL = "crystal_ball"
    SOURCE_MANUAL = "manual"
    SOURCE_CHOICES = (
        (SOURCE_CRYSTAL_BALL, "Crystal Ball Import"),
        (SOURCE_MANUAL, "Manual"),
    )

    metric = models.ForeignKey(
        "corporate_risk.RiskMetric",
        on_delete=models.CASCADE,
        related_name="forecast_assumptions",
        verbose_name="Risk Metric",
    )
    forecast_date = models.DateField(verbose_name="Bulan Forecast")
    distribution_type = models.CharField(
        max_length=20,
        choices=MonteCarloKorporatConfig.DISTRIBUTION_CHOICES,
        default="normal",
        verbose_name="Distribusi",
    )
    mean_value = models.DecimalField(max_digits=24, decimal_places=4, verbose_name="Mean / P50")
    stddev_value = models.DecimalField(max_digits=24, decimal_places=4, verbose_name="Standard Deviation")
    p15_value = models.DecimalField(
        max_digits=24, decimal_places=4, null=True, blank=True, verbose_name="P15.865254 Referensi"
    )
    source_type = models.CharField(
        max_length=20, choices=SOURCE_CHOICES, default=SOURCE_CRYSTAL_BALL, verbose_name="Sumber"
    )
    source_file = models.CharField(max_length=255, blank=True, default="", verbose_name="Nama File Sumber")
    source_sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True, verbose_name="SHA256 Sumber")
    source_sheet = models.CharField(max_length=100, blank=True, default="", verbose_name="Sheet Sumber")
    source_metadata = models.JSONField(default=dict, blank=True, verbose_name="Metadata Sumber")
    is_active = models.BooleanField(default=True, verbose_name="Aktif")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Monte Carlo Forecast Assumption"
        verbose_name_plural = "Monte Carlo Forecast Assumptions"
        ordering = ("metric", "forecast_date")
        constraints = [
            models.UniqueConstraint(
                fields=("metric", "forecast_date", "source_type", "source_sha256"),
                name="uniq_mc_assumption_metric_month_source",
            )
        ]

    def __str__(self):
        return f"{self.metric} - {self.forecast_date:%Y-%m} ({self.distribution_type})"


class MultiMetricMonteCarloResult(models.Model):
    FORECASTING_METHOD_CHOICES = (
        ("best_fit_normal_growth", "Best Fit - Normal Growth Monte Carlo"),
        ("double_exponential_smoothing", "Double Exponential Smoothing"),
        ("moving_average", "Moving Average"),
        ("linear_trend", "Linear Trend"),
    )

    PREDICTION_INTERVAL_CHOICES = (
        ("5_95", "5% dan 95%"),
        ("10_90", "10% dan 90%"),
        ("20_80", "20% dan 80%"),
    )

    corporate_risk_item = models.ForeignKey(
        "risk.ProfilRisikoKorporatItem",
        on_delete=models.CASCADE,
        related_name="multi_metric_results",
        verbose_name="Item Risiko Korporat",
    )
    forecast_periode = models.ForeignKey(
        "masterdata.PeriodeLaporan",
        on_delete=models.PROTECT,
        verbose_name="Periode Forecast",
    )
    SCENARIO_CHOICES = (
        (40, "P40 - Moderat"),
        (50, "P50 - Median"),
        (60, "P60 - Konservatif ringan"),
        (80, "P80 - Konservatif"),
        (90, "P90 - Stress scenario"),
    )

    scenario_percentile = models.PositiveSmallIntegerField(
        choices=SCENARIO_CHOICES,
        default=80,
        verbose_name="Scenario Percentile",
    )
    forecasting_method = models.CharField(
        max_length=40,
        choices=FORECASTING_METHOD_CHOICES,
        default="best_fit_normal_growth",
        verbose_name="Pilihan Forecasting / Prediksi Time Series",
    )
    forecast_periods = models.PositiveSmallIntegerField(
        default=9,
        validators=[MaxValueValidator(24, "Periods to Forecast maksimal 24 bulan.")],
        verbose_name="Periods to Forecast",
        help_text="Jumlah periode/bulan ke depan yang diproyeksikan (maksimal 24).",
    )
    prediction_interval = models.CharField(
        max_length=10,
        choices=PREDICTION_INTERVAL_CHOICES,
        default="5_95",
        verbose_name="Prediction Interval",
    )
    n_simulations = models.PositiveIntegerField(
        default=10000,
        validators=[MinValueValidator(1000), MAX_TRIALS_VALIDATOR],
        verbose_name="Monte Carlo Trials",
        help_text="1,000 sampai 100,000 trials. Rekomendasi 10,000 trials untuk hasil yang lebih stabil.",
    )
    distribution_type = models.CharField(
        max_length=20,
        choices=MonteCarloKorporatConfig.DISTRIBUTION_CHOICES,
        default="normal",
        verbose_name="Model Distribusi Monte Carlo",
        help_text="Pilih model distribusi setelah melihat rekomendasi sistem.",
    )
    recommended_distribution = models.CharField(max_length=50, blank=True)
    distribution_reason_summary = models.TextField(blank=True)
    distribution_reason_detail = models.TextField(blank=True)
    distribution_limitations = models.TextField(blank=True)
    distribution_confidence = models.CharField(max_length=20, blank=True)
    distribution_data_quality_warnings = models.JSONField(default=list, blank=True)
    selected_distribution = models.CharField(max_length=50, blank=True)
    selected_distribution_justification = models.TextField(blank=True)
    composite_score = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        default=0,
        verbose_name="Composite Risk Score",
    )
    p80_score = models.DecimalField(
        max_digits=18,
        decimal_places=4,
        default=0,
        verbose_name="P80 Composite Score",
    )
    forecast_total = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    target_value = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    target_gap = models.DecimalField(max_digits=24, decimal_places=4, default=0)
    average_selling_price = models.DecimalField(max_digits=24, decimal_places=4, default=0)
    potential_loss = models.DecimalField(max_digits=24, decimal_places=4, default=0)
    probability_achieve_target = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    probability_not_achieve_target = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    target_status = models.CharField(max_length=30, blank=True, default="")
    risk_status = models.CharField(max_length=30, blank=True, default="")
    worst_case_value = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    baseline_value = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    best_case_value = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    var_95 = models.DecimalField(max_digits=24, decimal_places=4, default=0)
    requires_mitigation = models.BooleanField(default=False)
    status_hasil = models.CharField(
        max_length=100,
        blank=True,
        default="",
        verbose_name="Status Hasil",
    )
    metric_snapshot = models.JSONField(
        blank=True,
        default=dict,
        verbose_name="Snapshot Metric",
    )
    simulation_snapshot = models.JSONField(
        blank=True,
        default=dict,
        verbose_name="Snapshot Simulasi",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Dibuat pada",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="Diubah pada",
    )

    class Meta:
        verbose_name = "Multi Metric Monte Carlo Result"
        verbose_name_plural = "Multi Metric Monte Carlo Results"
        ordering = ("-created_at",)
        unique_together = ("corporate_risk_item", "forecast_periode")

    # Dampak terhadap target sesuai referensi Excel:
    # dampak = target - (Best/Base/Worst)
    dampak_best_case = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    dampak_base_case = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)
    dampak_worst_case = models.DecimalField(max_digits=24, decimal_places=4, null=True, blank=True)

    def clean(self):
        super().clean()
        selected = self.selected_distribution or self.distribution_type
        if (
            selected
            and self.recommended_distribution
            and selected != self.recommended_distribution
            and not (self.selected_distribution_justification or "").strip()
        ):
            raise ValidationError({
                "selected_distribution_justification": (
                    "Justifikasi wajib diisi jika memilih model distribusi yang berbeda "
                    "dari rekomendasi sistem."
                )
            })

    def __str__(self):
        return f"{self.corporate_risk_item} - {self.forecast_periode}"
    


class MultiMetricAIInsightKorporat(models.Model):
    multi_metric_result = models.OneToOneField(
        "MultiMetricMonteCarloResult",
        on_delete=models.CASCADE,
        related_name="ai_insight_multi_metric",
    )
    executive_summary = models.TextField()
    key_findings = models.TextField()
    recommended_actions = models.TextField()
    user_context = models.TextField(
        blank=True,
        default="",
        help_text=(
            "Konteks tambahan dari user saat AI Insight dibuat. "
            "Konteks ini tidak menggantikan fakta/angka hasil Monte Carlo."
        ),
    )
    management_decision_draft = models.TextField(
        blank=True,
        default="",
        help_text=(
            "Draft ringkas Management Decision yang diturunkan dari AI Insight yang sama. "
            "Draft ini belum merupakan keputusan final manajemen."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "AI Insight Multi Metric Korporat"
        verbose_name_plural = "AI Insight Multi Metric Korporat"

    def __str__(self):
        return f"AI Insight - {self.multi_metric_result}"

class CorporateKRIDraft(models.Model):
    risk = models.ForeignKey("risk.ProfilRisikoKorporatItem", on_delete=models.PROTECT, related_name="draft_kri_register")
    code = models.CharField(max_length=80)
    domain = models.CharField(max_length=2, choices=[("TI", "TI"), ("OT", "OT"), ("BU", "BID/UB")])
    category = models.CharField(max_length=100)
    indicator = models.TextField()
    green = models.TextField()
    yellow = models.TextField()
    red = models.TextField()
    frequency = models.CharField(max_length=50)
    pic = models.TextField()
    evidence = models.TextField()
    source_notes = models.JSONField(default=dict, blank=True)
    review_notes = models.TextField(blank=True, default="")
    source_sha256 = models.CharField(max_length=64)
    source_file = models.CharField(max_length=255)
    source_page = models.PositiveIntegerField(default=1)
    revision = models.CharField(max_length=20, default="R1")
    proposer = models.CharField(max_length=100, default="UB INFRA")
    status = models.CharField(max_length=20, choices=[("draft", "Draft")], default="draft", editable=False)
    class Meta:
        verbose_name = "Draft KRI Korporat"
        verbose_name_plural = "Draft KRI Korporat"
        ordering = ("domain", "code")
        constraints = [models.UniqueConstraint(fields=("risk", "code"), name="uniq_corp_kri_draft_code"), models.CheckConstraint(condition=models.Q(status="draft"), name="corp_kri_draft_only")]

    @property
    def takeout_label(self):
        from .kri_takeout_state import label
        return label(self)

    @property
    def takeout_proposed(self):
        from .kri_takeout_state import proposed
        return proposed(self)

    @property
    def takeout_excluded(self):
        from .kri_takeout_state import excluded
        return excluded(self)

    @property
    def governed_weight(self):
        from .kri_takeout_state import effective
        return effective(self)

    def __str__(self):
        return f"{self.code} — {self.category}"

from .kri_agreement_models import KRIAgreement, KRIAgreementItem, KRIAgreementEvidence  # PRISMA_KRI_BA_V1

from .kri_workflow_models import KRIReviewWorkflow, KRIReviewEvent  # PRISMA_KRI_WORKFLOW_V1

from .kri_monitoring_models import KRIMonitorSetup, KRIRealization  # PRISMA_KRI_MONITORING_V1

from .kri_takeout_models import KRITakeOutEvent, KRIWeightApproval
