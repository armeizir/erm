from datetime import time
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils import timezone

from .models import AwarenessCampaign, AwarenessEmailSchedule, AwarenessEmailDelivery
from .notifications import render_awareness_notification
from .scheduler_core import WEEKDAYS, WIB


class ScheduleForm(forms.ModelForm):
    weekdays = forms.MultipleChoiceField(label="Hari pengiriman", choices=WEEKDAYS,
                                         required=False, widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = AwarenessEmailSchedule
        fields = ("recipient", "enabled", "frequency", "weekdays", "start_date", "end_date", "send_time")
        labels = {"recipient": "Email tujuan", "enabled": "Aktifkan pengiriman otomatis",
                  "frequency": "Frekuensi", "start_date": "Tanggal mulai",
                  "end_date": "Tanggal berakhir", "send_time": "Jam pengiriman (WIB)"}
        widgets = {"start_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
                   "end_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
                   "send_time": forms.TimeInput(format="%H:%M", attrs={"type": "time", "step": "60"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["weekdays"] = (self.instance.weekdays or "").split(",")
        self.fields["recipient"].help_text = "Satu alamat email resmi; bukan daftar seluruh peserta."

    def clean_weekdays(self):
        return ",".join(sorted(self.cleaned_data["weekdays"]))


def can_schedule(request):
    user = request.user
    return bool(user.is_active and user.is_staff and user.is_superuser)


class AwarenessScheduleAdminMixin:
    def get_list_display(self, request):
        existing = tuple(super().get_list_display(request))
        return existing + ("scheduler_link",) if can_schedule(request) else existing

    def get_urls(self):
        return [
            path("<int:campaign_id>/email-schedule/",
                 self.admin_site.admin_view(self.scheduler_view), name="awareness_email_schedule"),
            path("<int:campaign_id>/email-schedule/preview/",
                 self.admin_site.admin_view(self.scheduler_preview), name="awareness_email_schedule_preview"),
        ] + super().get_urls()

    def scheduler_link(self, obj):
        url = reverse(f"{self.admin_site.name}:awareness_email_schedule", args=[obj.pk])
        return format_html('<a class="button" href="{}">Jadwal Email</a>', url)

    scheduler_link.short_description = "Jadwal Notifikasi"

    def scheduler_view(self, request, campaign_id):
        if not can_schedule(request):
            raise PermissionDenied
        if request.method not in ("GET", "POST", "HEAD"):
            from django.http import HttpResponseNotAllowed
            return HttpResponseNotAllowed(["GET", "POST", "HEAD"])
        campaign = get_object_or_404(AwarenessCampaign, pk=campaign_id)
        schedule = AwarenessEmailSchedule.objects.filter(campaign=campaign).first()
        today = timezone.now().astimezone(WIB).date()
        instance = schedule or AwarenessEmailSchedule(
            campaign=campaign, recipient=campaign.notification_test_email,
            start_date=max(campaign.start_date, min(today, campaign.end_date)),
            end_date=campaign.end_date, send_time=time(8, 0))
        url = reverse(f"{self.admin_site.name}:awareness_email_schedule", args=[campaign.pk])
        if request.method == "POST" and request.POST.get("action") == "disable":
            AwarenessEmailSchedule.objects.filter(campaign=campaign).update(
                enabled=False, updated_by=request.user, updated_at=timezone.now())
            messages.success(request, "Jadwal dinonaktifkan. Riwayat tetap tersimpan.")
            return redirect(url)
        form = ScheduleForm(request.POST if request.method == "POST" else None, instance=instance)
        if request.method == "POST" and form.is_valid():
            value = form.save(commit=False)
            value.updated_by = request.user
            try:
                value.save()
            except IntegrityError:
                form.add_error(None, "Jadwal berubah bersamaan. Muat ulang halaman.")
            else:
                messages.success(request, "Jadwal disimpan. Tidak ada email dikirim dari halaman ini.")
                return redirect(url)
        return TemplateResponse(request, "admin/awareness/scheduler/index.html", {
            **self.admin_site.each_context(request), "title": "Jadwal Email Awareness",
            "campaign": campaign, "form": form, "schedule": schedule,
            "history": AwarenessEmailDelivery.objects.filter(campaign=campaign)[:100],
            "back_url": reverse(f"{self.admin_site.name}:awareness_awarenesscampaign_changelist"),
            "preview_url": reverse(f"{self.admin_site.name}:awareness_email_schedule_preview", args=[campaign.pk]),
        })

    def scheduler_preview(self, request, campaign_id):
        if not can_schedule(request):
            raise PermissionDenied
        if request.method not in ("GET", "HEAD"):
            from django.http import HttpResponseNotAllowed
            return HttpResponseNotAllowed(["GET", "HEAD"])
        campaign = get_object_or_404(AwarenessCampaign, pk=campaign_id)
        schedule = AwarenessEmailSchedule.objects.filter(campaign=campaign).first()
        _, subject, _, html = render_awareness_notification(campaign, request=request)
        return TemplateResponse(request, "admin/awareness/scheduler/preview.html", {
            **self.admin_site.each_context(request), "title": "Preview Email Awareness",
            "campaign": campaign, "recipient": schedule.recipient if schedule else campaign.notification_test_email,
            "subject": subject, "email_html": html,
            "back_url": reverse(f"{self.admin_site.name}:awareness_email_schedule", args=[campaign.pk]),
        })
