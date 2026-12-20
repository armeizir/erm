from django.core.exceptions import ValidationError
from django.utils import timezone
from urllib.parse import urlsplit

from .models import AwarenessEmailSchedule, AwarenessEmailDelivery
from .notifications import send_awareness_notification
from .scheduler_core import due_slot, WIB


def validate_base_url(value):
    url = urlsplit(value or "")
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("Gunakan base URL HTTPS tanpa path, contoh https://erm.plnbatam.com")
    return value.rstrip("/")


def tick(*, send=False, base_url=None, now=None):
    if send:
        base_url = validate_base_url(base_url)
    fixed_now = now
    for schedule in AwarenessEmailSchedule.objects.filter(enabled=True).select_related("campaign").order_by("pk"):
        try:
            slot = due_slot(schedule, fixed_now or timezone.now())
            if not slot:
                continue
            schedule.full_clean()
        except (ValidationError, ValueError):
            yield schedule.campaign_id, "INVALID"
            continue
        key = dict(campaign_id=schedule.campaign_id, scheduled_date=slot.date())
        if AwarenessEmailDelivery.objects.filter(**key).exists():
            yield schedule.campaign_id, "SKIPPED_ALREADY_RESERVED"
            continue
        if not send:
            yield schedule.campaign_id, "DRY_RUN_DUE"
            continue
        # Reserve durably BEFORE network I/O; a crash does not trigger a resend.
        delivery, created = AwarenessEmailDelivery.objects.get_or_create(
            **key, defaults={"scheduled_time": schedule.send_time,
                             "recipient": schedule.recipient})
        if not created:
            yield schedule.campaign_id, "SKIPPED_ALREADY_RESERVED"
            continue
        # A changed/disabled schedule must not dispatch a stale reservation.
        current = AwarenessEmailSchedule.objects.filter(pk=schedule.pk).select_related("campaign").first()
        if (not current or current.updated_at != schedule.updated_at
                or due_slot(current, fixed_now or timezone.now()) != slot):
            status, detail = "cancelled", "Jadwal berubah atau periode berakhir sebelum kirim."
        else:
            try:
                current.full_clean()
                with timezone.override(WIB):
                    count = send_awareness_notification(current.campaign, [delivery.recipient], base_url=base_url)
                status, detail = (("accepted", "Backend menerima satu pesan; bukan bukti diterima inbox.")
                                  if count == 1 else
                                  ("unconfirmed", "Backend tidak mengonfirmasi satu pesan. Periksa manual."))
            except Exception as exc:
                # Store class only: SMTP exception text can contain addresses/secrets.
                status, detail = "unconfirmed", "Perlu cek manual: " + type(exc).__name__[:100]
        delivery.status = status
        delivery.detail = detail
        delivery.finished_at = timezone.now()
        delivery.save(update_fields=["status", "detail", "finished_at"])
        yield schedule.campaign_id, status.upper()
