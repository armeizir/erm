from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.core.validators import MinValueValidator, MaxValueValidator
from .structure import TEMPLATE

class RiskProfileBook(models.Model):
    title = models.CharField("Judul buku", max_length=250)
    year = models.PositiveSmallIntegerField("Tahun", validators=[MinValueValidator(2000), MaxValueValidator(2100)])
    edition = models.CharField("Revisi buku", max_length=20, default="R0")
    profile = models.ForeignKey("risk.ProfilRisikoKorporatSummary", verbose_name="Versi profil risiko", on_delete=models.PROTECT)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_risk_books")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-year", "-created_at")
        verbose_name = "Buku Profil Risiko"
        verbose_name_plural = "Register Buku Profil Risiko"
        constraints = [models.UniqueConstraint(fields=["year", "edition"], name="risk_book_unique_year_edition")]

    def __str__(self):
        return f"{self.title} — {self.edition}"

    def clean(self):
        super().clean()
        if self.profile_id and self.year != self.profile.tahun:
            raise ValidationError({"profile": "Tahun profil harus sama dengan tahun buku."})
        if self.pk:
            old = type(self).objects.filter(pk=self.pk).values("year", "profile_id", "edition").first()
            if old and (old["year"], old["profile_id"], old["edition"]) != (self.year, self.profile_id, self.edition):
                raise ValidationError("Identitas tahun, revi­si dan profil sumber tidak dapat diubah. Buat buku baru.")

    @transaction.atomic
    def seed_structure(self):
        # Idempotent; never update existing content.
        for order, (code, label, kind, required, source) in enumerate(TEMPLATE, 1):
            self.sections.get_or_create(code=code, defaults={
                "title": label.format(year=self.year), "position": order,
                "kind": kind, "required": required, "source_hint": source,
            })

    def progress(self):
        rows = list(self.sections.filter(required=True).values_list("content","reviewed"))
        total = sum(x[3] for x in TEMPLATE)
        done = sum(bool(content.strip() and reviewed) for content, reviewed in rows)
        return done, total, round(100 * done / total, 1)

class BookSection(models.Model):
    book = models.ForeignKey(RiskProfileBook, related_name="sections", on_delete=models.CASCADE)
    code = models.CharField(max_length=12)
    title = models.CharField(max_length=250)
    position = models.PositiveIntegerField()
    kind = models.CharField(max_length=12, choices=[("front","Bagian awal/lampiran"),("heading","Judul"),("content","Isi")])
    required = models.BooleanField(default=True)
    source_hint = models.CharField(max_length=150, blank=True)
    content = models.TextField("Narasi", blank=True)
    source_note = models.CharField("Referensi sumber", max_length=500, blank=True)
    reviewed = models.BooleanField("Selesai ditinjau penyusun", default=False)
    version = models.PositiveIntegerField(default=0)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="edited_risk_book_sections")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position",)
        constraints = [models.UniqueConstraint(fields=["book","code"], name="risk_book_unique_section_code")]

    def __str__(self):
        return f"{self.code} {self.title}"


# Risk Book V1.2A
from .block_models import BookBlock

from .approval_models import BookApprovalRound, BookApprovalEvent
from .approval_mail_models import BookApprovalMail


from .inherent_models import InherentRiskJustification
