from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from .scheduler_core import FREQUENCIES, parse_days


class AwarenessEmailSchedule(models.Model):
    campaign = models.OneToOneField("awareness.AwarenessCampaign", on_delete=models.CASCADE,
                                    related_name="email_schedule")
    recipient = models.EmailField()
    enabled = models.BooleanField(default=False)
    frequency = models.CharField(max_length=8, choices=FREQUENCIES, default="weekly")
    weekdays = models.CharField(max_length=13, blank=True, default="0,3")
    start_date = models.DateField()
    end_date = models.DateField()
    send_time = models.TimeField()
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    def clean(self):
        super().clean()
        errors = {}
        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors["end_date"] = "Tanggal berakhir tidak boleh sebelum tanggal mulai."
        if self.frequency == "once" and self.start_date != self.end_date:
            errors["end_date"] = "Untuk satu kali pengiriman, tanggal harus sama."
        try:
            days = parse_days(self.weekdays)
            if self.frequency == "weekly" and not days:
                errors["weekdays"] = "Pilih minimal satu hari."
        except ValueError:
            errors["weekdays"] = "Hari tidak valid."
        if self.send_time and (self.send_time.second or self.send_time.microsecond):
            errors["send_time"] = "Gunakan jam dan menit tanpa detik."
        if self.campaign_id:
            campaign = self.campaign
            if self.start_date and self.start_date < campaign.start_date:
                errors["start_date"] = "Tidak boleh sebelum periode campaign."
            if self.end_date and self.end_date > campaign.end_date:
                errors["end_date"] = "Tidak boleh melewati akhir campaign."
            if self.enabled and not campaign.is_active:
                errors["enabled"] = "Campaign tidak aktif."
        if errors:
            raise ValidationError(errors)


class AwarenessEmailDelivery(models.Model):
    STATES = (("processing", "Sedang diproses / perlu cek"),
              ("accepted", "Diterima backend email"),
              ("unconfirmed", "Gagal / belum terkonfirmasi"),
              ("cancelled", "Dibatalkan sebelum dikirim"))
    campaign = models.ForeignKey("awareness.AwarenessCampaign", on_delete=models.CASCADE,
                                 related_name="email_deliveries")
    scheduled_date = models.DateField()
    scheduled_time = models.TimeField()
    recipient = models.EmailField()
    status = models.CharField(max_length=12, choices=STATES, default="processing")
    detail = models.CharField(max_length=160, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-scheduled_date", "-created_at")
        constraints = [models.UniqueConstraint(fields=("campaign", "scheduled_date"),
                                               name="awareness_email_once_per_day")]
