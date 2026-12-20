"""Pure schedule calculation; WIB, one automatic dispatch per campaign/date."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

WIB = ZoneInfo("Asia/Jakarta")
WINDOW_MINUTES = 15
WEEKDAYS = tuple((str(n), name) for n, name in enumerate(
    ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
))
FREQUENCIES = (("once", "Satu kali"), ("daily", "Harian"), ("weekly", "Mingguan"))


def parse_days(value):
    if not value:
        return set()
    values = value.split(",")
    if any(x not in dict(WEEKDAYS) for x in values):
        raise ValueError("Hari tidak valid")
    return set(values)


def due_slot(schedule, now):
    """No catch-up beyond 15 min; never send before/after the campaign."""
    if now.tzinfo is None:
        raise ValueError("Waktu harus timezone-aware")
    local = now.astimezone(WIB)
    day = local.date()
    campaign = schedule.campaign
    if not schedule.enabled or not campaign.is_active:
        return None
    if not (schedule.start_date <= day <= schedule.end_date
            and campaign.start_date <= day <= campaign.end_date):
        return None
    if schedule.frequency == "once":
        if day != schedule.start_date:
            return None
    elif schedule.frequency == "weekly":
        if str(day.weekday()) not in parse_days(schedule.weekdays):
            return None
    elif schedule.frequency != "daily":
        raise ValueError("Frekuensi tidak valid")
    slot = datetime.combine(day, schedule.send_time, tzinfo=WIB)
    return slot if slot <= local < slot + timedelta(minutes=WINDOW_MINUTES) else None
