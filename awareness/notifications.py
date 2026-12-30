from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.mail import EmailMultiAlternatives, get_connection
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from risk.models import AppSetting

from .models import AwarenessAttempt, AwarenessCampaign


MONTH_NAMES = {
    1: "Januari",
    2: "Februari",
    3: "Maret",
    4: "April",
    5: "Mei",
    6: "Juni",
    7: "Juli",
    8: "Agustus",
    9: "September",
    10: "Oktober",
    11: "November",
    12: "Desember",
}


def active_awareness_campaigns(at=None):
    at = at or timezone.localdate()
    AwarenessCampaign.close_expired(at=at)
    return AwarenessCampaign.objects.filter(
        is_active=True,
        start_date__lte=at,
        end_date__gte=at,
    ).order_by("-start_date", "title")


def eligible_awareness_users():
    return (
        get_user_model().objects
        .filter(is_active=True, email__isnull=False)
        .exclude(email="")
        .order_by("username")
    )


def pending_awareness_users(campaign):
    attempted_ids = AwarenessAttempt.objects.filter(
        campaign=campaign
    ).values_list("user_id", flat=True)

    return eligible_awareness_users().exclude(
        id__in=attempted_ids
    )



def awareness_base_url(request=None, base_url=None):
    if request:
        return request.build_absolute_uri("/").rstrip("/")
    if base_url:
        return base_url.rstrip("/")
    configured = getattr(settings, "AWARENESS_BASE_URL", "") or getattr(settings, "BASE_URL", "")
    if configured:
        return configured.rstrip("/")
    hosts = [host for host in getattr(settings, "ALLOWED_HOSTS", []) if host and host != "*"]
    host = hosts[0] if hosts else "127.0.0.1:8001"
    scheme = "http" if host.startswith(("localhost", "127.", "[::1]")) else "https"
    return f"{scheme}://{host}".rstrip("/")


def campaign_material_url(campaign, request=None, base_url=None):
    return f"{awareness_base_url(request=request, base_url=base_url)}{reverse('awareness:campaign_material', args=[campaign.pk])}"


def campaign_participants_url(campaign, request=None, base_url=None):
    return f"{awareness_base_url(request=request, base_url=base_url)}{reverse('awareness:campaign_participants', args=[campaign.pk])}"


def campaign_period_text(campaign):
    start = campaign.start_date
    end = campaign.end_date
    if start.month == end.month and start.year == end.year:
        return f"{start.day} s/d {end.day} {MONTH_NAMES[end.month]} {end.year}"
    return (
        f"{start.day} {MONTH_NAMES[start.month]} {start.year} "
        f"s/d {end.day} {MONTH_NAMES[end.month]} {end.year}"
    )


def campaign_subject(campaign):
    month_label = f"{MONTH_NAMES[campaign.start_date.month]} {campaign.start_date.year}"
    if campaign.has_ended():
        return f"Terima Kasih atas Partisipasi {campaign.title}"
    return f"Pelaksanaan {campaign.title} Bulan {month_label}"


def _progress_color(percent):
    if percent >= 80:
        return "#169c43"
    if percent >= 60:
        return "#f4b400"
    return "#e6354f"


def awareness_progress_rows(campaign):
    User = get_user_model()
    completed_statuses = [
        AwarenessAttempt.STATUS_SUBMITTED,
        AwarenessAttempt.STATUS_PASSED,
        AwarenessAttempt.STATUS_FAILED,
        AwarenessAttempt.STATUS_EXPIRED,
    ]
    responded_ids = set(
        AwarenessAttempt.objects.filter(campaign=campaign, status__in=completed_statuses)
        .values_list("user_id", flat=True)
        .distinct()
    )
    unit_targets = list(campaign.unit_targets.filter(is_active=True).order_by("order", "unit_name"))
    if unit_targets:
        rows = []
        total_employee_count = 0
        total_respondent_count = 0
        for target in unit_targets:
            member_ids = set(
                User.objects.filter(
                    is_active=True,
                    groups__name__iexact=target.unit_name,
                ).values_list("id", flat=True)
            )
            # Target manual merepresentasikan jumlah pegawai dalam unit
            # organisasi. Penugasan lintas unit (misalnya pairing officer MRK)
            # tidak mengubah unit asal pegawai dan tidak boleh menambah jumlah
            # responden unit pada email awareness.
            respondent_count = len(member_ids & responded_ids)
            employee_count = target.employee_count
            pending_count = max(employee_count - respondent_count, 0)
            percent = min(round((respondent_count / employee_count) * 100), 100) if employee_count else 0
            total_employee_count += employee_count
            total_respondent_count += respondent_count
            rows.append({
                "unit": target.unit_name,
                "employee_count": employee_count,
                "respondent_count": respondent_count,
                "pending_count": pending_count,
                "percent": percent,
                "color": _progress_color(percent),
                "highlight": percent >= 100,
            })

        total_pending_count = max(total_employee_count - total_respondent_count, 0)
        total_percent = min(round((total_respondent_count / total_employee_count) * 100), 100) if total_employee_count else 0
        return {
            "rows": rows,
            "total": {
                "employee_count": total_employee_count,
                "respondent_count": total_respondent_count,
                "pending_count": total_pending_count,
                "percent": total_percent,
                "color": _progress_color(total_percent),
            },
        }

    groups = Group.objects.exclude(name__startswith="ROLE -").order_by("name")
    rows = []
    total_user_ids = set()
    total_responded_ids = set()

    for group in groups:
        member_ids = set(
            User.objects.filter(is_active=True, groups=group).values_list("id", flat=True)
        )
        # Unit organisasi Awareness mengikuti group pengguna. Penugasan lintas
        # unit hanya menentukan peran pada workflow risiko dan tidak memindahkan
        # pegawai ke unit tempat ia ditugaskan.
        user_ids = member_ids
        if not user_ids:
            continue

        unit_responded_ids = user_ids & responded_ids
        employee_count = len(user_ids)
        respondent_count = len(unit_responded_ids)
        pending_count = max(employee_count - respondent_count, 0)
        percent = round((respondent_count / employee_count) * 100) if employee_count else 0
        total_user_ids.update(user_ids)
        total_responded_ids.update(unit_responded_ids)
        rows.append({
            "unit": group.name,
            "employee_count": employee_count,
            "respondent_count": respondent_count,
            "pending_count": pending_count,
            "percent": percent,
            "color": _progress_color(percent),
            "highlight": percent >= 100,
        })

    total_employee_count = len(total_user_ids)
    total_respondent_count = len(total_responded_ids)
    total_pending_count = max(total_employee_count - total_respondent_count, 0)
    total_percent = round((total_respondent_count / total_employee_count) * 100) if total_employee_count else 0
    return {
        "rows": rows,
        "total": {
            "employee_count": total_employee_count,
            "respondent_count": total_respondent_count,
            "pending_count": total_pending_count,
            "percent": total_percent,
            "color": _progress_color(total_percent),
        },
    }



def _understanding_label(average_score):
    if average_score is None:
        return "Belum Ada Data"
    if average_score >= 85:
        return "Sangat Baik"
    if average_score >= 70:
        return "Baik"
    if average_score >= 60:
        return "Cukup"
    return "Perlu Ditingkatkan"


# C8 / R1-N01: a group average over fewer people than this reveals their individual scores.
MIN_RESPONDENTS_SHOWN = 3


def awareness_group_result_rows(campaign, hide_small_groups=False):
    """Summarise the latest completed result of each user by organisation group.

    With hide_small_groups (the closing email) a group with one or two respondents is left out, and the
    total counts only the people in the groups shown, so a hidden group cannot be subtracted back out.
    """
    User = get_user_model()
    completed = (
        AwarenessAttempt.objects.filter(
            campaign=campaign,
            status__in=[
                AwarenessAttempt.STATUS_PASSED,
                AwarenessAttempt.STATUS_FAILED,
            ],
        )
        .select_related("user")
        .order_by("user_id", "-submitted_at", "-started_at", "-attempt_number")
    )

    latest_by_user = {}
    for attempt in completed:
        latest_by_user.setdefault(attempt.user_id, attempt)

    unit_targets = list(campaign.unit_targets.filter(is_active=True).order_by("order", "unit_name"))
    if unit_targets:
        units = [(target.unit_name, target.unit_name) for target in unit_targets]
    else:
        units = [
            (group.name, group.name)
            for group in Group.objects.exclude(name__startswith="ROLE -").order_by("name")
        ]

    rows = []
    shown_attempts = {}
    hidden_groups = 0
    for unit_label, group_name in units:
        member_ids = set(
            User.objects.filter(is_active=True, groups__name__iexact=group_name)
            .values_list("id", flat=True)
        )
        attempts = [latest_by_user[user_id] for user_id in member_ids if user_id in latest_by_user]
        respondent_count = len(attempts)
        if hide_small_groups and 0 < respondent_count < MIN_RESPONDENTS_SHOWN:
            hidden_groups += 1
            continue
        shown_attempts.update((attempt.user_id, attempt) for attempt in attempts)
        scores = [float(attempt.score or 0) for attempt in attempts]
        average_score = round(sum(scores) / respondent_count, 2) if respondent_count else None
        passed_count = sum(
            1 for attempt in attempts if attempt.status == AwarenessAttempt.STATUS_PASSED
        )
        failed_count = sum(
            1 for attempt in attempts if attempt.status == AwarenessAttempt.STATUS_FAILED
        )
        pass_rate = round((passed_count / respondent_count) * 100) if respondent_count else 0

        rows.append({
            "unit": unit_label,
            "respondent_count": respondent_count,
            "average_score": average_score,
            "passed_count": passed_count,
            "failed_count": failed_count,
            "pass_rate": pass_rate,
            "understanding": _understanding_label(average_score),
        })

    total_attempts = list((shown_attempts if hide_small_groups else latest_by_user).values())
    total_respondents = len(total_attempts)
    total_scores = [float(attempt.score or 0) for attempt in total_attempts]
    total_average_score = (
        round(sum(total_scores) / total_respondents, 2) if total_respondents else None
    )
    total_passed = sum(
        1 for attempt in total_attempts if attempt.status == AwarenessAttempt.STATUS_PASSED
    )
    total_failed = sum(
        1 for attempt in total_attempts if attempt.status == AwarenessAttempt.STATUS_FAILED
    )
    total_pass_rate = round((total_passed / total_respondents) * 100) if total_respondents else 0

    return {
        "rows": rows,
        "hidden_groups": hidden_groups,
        # Respondents the total leaves out: in a hidden group only, or in no listed group at all.
        "excluded_respondents": len(latest_by_user) - len(shown_attempts) if hide_small_groups else 0,
        "total": {
            "respondent_count": total_respondents,
            "average_score": total_average_score,
            "passed_count": total_passed,
            "failed_count": total_failed,
            "pass_rate": total_pass_rate,
            "understanding": _understanding_label(total_average_score),
        },
    }

# PRISMA_AWARENESS_SCHEDULER_V1
def render_awareness_notification(campaign, request=None, base_url=None):
    app_setting = AppSetting.get_solo()
    is_closed = campaign.has_ended()
    progress = awareness_progress_rows(campaign)
    group_results = awareness_group_result_rows(campaign, hide_small_groups=True)
    context = {
        "campaign": campaign,
        "app_setting": app_setting,
        "is_closed": is_closed,
        "material_url": campaign_material_url(campaign, request=request, base_url=base_url),
        "participants_url": campaign_participants_url(campaign, request=request, base_url=base_url),
        "period_text": campaign_period_text(campaign),
        "month_year": f"{MONTH_NAMES[campaign.start_date.month]} {campaign.start_date.year}",
        "email_heading": campaign.email_heading,
        "email_subheading": campaign.email_subheading,
        "progress_rows": progress["rows"],
        "progress_total": progress["total"],
        "result_rows": group_results["rows"],
        "result_total": group_results["total"],
        "result_hidden_groups": group_results["hidden_groups"],
        "result_excluded_respondents": group_results["excluded_respondents"],
        "footer_year": campaign.start_date.year,
    }
    subject = campaign_subject(campaign)
    text_body = render_to_string("awareness/email/notification.txt", context)
    html_body = render_to_string("awareness/email/notification.html", context)
    return app_setting, subject, text_body, html_body


def send_awareness_notification(campaign, recipients, request=None, base_url=None):
    recipients = [email for email in recipients if email]
    if not recipients:
        return 0
    app_setting, subject, text_body, html_body = render_awareness_notification(
        campaign, request=request, base_url=base_url)
    from_email = app_setting.default_from_email or getattr(settings, "DEFAULT_FROM_EMAIL", None)
    connection = None
    if app_setting.email_smtp_aktif and app_setting.email_host:
        connection = get_connection(
            backend="django.core.mail.backends.smtp.EmailBackend",
            host=app_setting.email_host,
            port=app_setting.email_port,
            username=app_setting.email_host_user or None,
            password=app_setting.runtime_email_host_password or None,
            use_tls=app_setting.email_use_tls,
            use_ssl=app_setting.email_use_ssl,
        )

    message = EmailMultiAlternatives(subject, text_body, from_email, recipients, connection=connection)
    message.attach_alternative(html_body, "text/html")
    return message.send()
