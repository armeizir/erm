"""Batch approval using existing transactional weight governance."""

from collections import defaultdict, Counter
from urllib.parse import urlencode

from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.http import HttpResponseBadRequest, HttpResponseNotAllowed
from django.shortcuts import render, redirect

from . import kri_batch_review as batch
from . import kri_workflow as wf
from . import kri_workflow_views as wv
from . import kri_profile_scope as ps
from . import kri_takeout_state as take
from . import kri_takeout as svc
from . import kri_kqr_views as kqr

from .kri_takeout_math import distribute
from .kri_weight_scenarios import (
    governance_report,
    source_summary,
    valid_approved_weights,
)


SALT = "prisma.kri.weight.batch.v28c"
MAX_AGE = 900
MAX_GROUPS = 30

MODES = {
    "preserve": "Pertahankan bobot sumber",
    "proportional": "Proporsional",
    "equal": "Merata",
}


def require_permission(user):

    if not batch.authorized(user) or not wf.mrk(user):
        raise PermissionDenied


def load_groups(user, profile):

    rows = list(
        ps.filter_profile(
            wv.scope(user), profile.pk
        )
        .select_related("risk__summary")
        .prefetch_related(
            "takeout_events", "agreement_items"
        )
        .order_by("pk")[:2001]
    )

    if len(rows) > 2000:
        raise ValidationError(
            "Cakupan batch melebihi 2000 KRI."
        )

    mapped = defaultdict(list)

    for row in rows:
        mapped[take.group_key(row)].append(row)

    return {
        str(group[0].pk): group
        for group in mapped.values()
    }


def choose_weights(rows, choice):

    if choice not in MODES:
        raise ValidationError("Metode pembobotan tidak valid.")

    mode = choice
    manual = None

    if choice == "preserve":

        mode = "manual"

        manual = {
            str(r.pk): take.source(r)
            for r in rows
        }

    try:
        weights = distribute(rows, mode, manual)

    except ValueError as exc:
        raise ValidationError(str(exc)) from None

    if not valid_approved_weights(weights, rows):
        raise ValidationError(
            "Total bobot harus tepat 100%."
        )

    return mode, weights


def prepare(group, choice, user, lock=False):

    require_permission(user)

    rows = take.group_rows(group[0], lock=lock)

    if {r.pk for r in rows} != {r.pk for r in group}:
        raise ValidationError(
            "Cakupan kelompok tidak lengkap."
        )

    svc.guard(rows)

    if any(take.unresolved(r) for r in rows):
        raise ValidationError(
            "Selesaikan keputusan take out terlebih dahulu."
        )

    retained = [
        r for r in rows
        if not take.excluded(r)
    ]

    approval, valid = take.approval(rows[0], rows)

    if (
        approval and valid
        and valid_approved_weights(
            approval.weights, retained
        )
    ):
        raise ValidationError(
            "Kelompok telah memiliki persetujuan yang berlaku."
        )

    mode, weights = choose_weights(
        retained, choice
    )

    expected = svc.token(rows)

    preview = take.digest([
        expected, mode, weights
    ])

    return {
        "token_item": {
            "anchor": group[0].pk,
            "choice": choice,
            "expected": expected,
            "preview": preview,
        },
        "mode": mode,
        "weights": weights,
        "label": (
            f"#{group[0].risk.no_risiko} — "
            f"{group[0].proposer} — "
            f"{group[0].domain}"
        ),
        "method": MODES[choice],
        "details": [
            {
                "code": r.code,
                "indicator": r.indicator,
                "source": take.source(r),
                "effective": take.effective(r),
                "proposed": weights[str(r.pk)],
            }
            for r in retained
        ],
    }


def issue_token(user, profile, plans):

    return signing.dumps(
        {
            "actor": str(user.pk),
            "profile": profile.pk,
            "items": [
                p["token_item"] for p in plans
            ],
        },
        salt=SALT,
        compress=True,
    )


@transaction.atomic
def commit(user, profile, raw_token, reason, confirmed):

    require_permission(user)

    if not confirmed:
        raise ValidationError("Konfirmasi MRK wajib.")

    reason = svc.reason_text(reason)

    try:
        payload = signing.loads(
            raw_token,
            salt=SALT,
            max_age=MAX_AGE
        )

    except signing.BadSignature:
        raise ValidationError(
            "Simulasi tidak valid atau kedaluwarsa."
        ) from None

    if (
        payload["actor"] != str(user.pk)
        or payload["profile"] != profile.pk
    ):
        raise PermissionDenied

    items = payload["items"]

    if (
        not items
        or len(items) > MAX_GROUPS
        or len({i["anchor"] for i in items}) != len(items)
    ):
        raise ValidationError("Pilihan batch tidak valid.")

    groups = load_groups(user, profile)

    plans = []

    # Lock kelompok dalam urutan PK yang konsisten.
    for item in sorted(items, key=lambda i: i["anchor"]):

        group = groups.get(str(item["anchor"]))

        if not group:
            raise ValidationError(
                "Kelompok tidak tersedia dalam profil."
            )

        plan = prepare(
            group,
            item["choice"],
            user,
            lock=True
        )

        if plan["token_item"] != item:
            raise ValidationError(
                "Data berubah. Lakukan simulasi ulang."
            )

        plans.append(plan)

    approvals = []

    # Semua persetujuan berada di dalam satu transaksi.
    for plan in plans:

        item = plan["token_item"]

        approval = svc.approve_weights(
            user,
            item["anchor"],
            plan["mode"],
            plan["weights"],
            reason,
            item["expected"],
            True,
            item["preview"],
        )

        approvals.append(approval.pk)

    return approvals


def dashboard(admin, request):

    require_permission(request.user)

    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    profile = ps.request_profile(request)

    if not profile:
        return HttpResponseBadRequest(
            "Profil risiko belum dipilih."
        )

    try:
        groups = load_groups(request.user, profile)

    except ValidationError as exc:
        return HttpResponseBadRequest(str(exc))

    path = kqr.route(admin, "weight_scenarios")

    url = path + "?" + urlencode({
        "profile": profile.pk,
        "batch": "1",
    })

    reports = []

    for pk, group in groups.items():

        retained = [
            r for r in group
            if not take.excluded(r)
        ]

        pending = sum(
            take.unresolved(r) for r in retained
        )

        governance = governance_report(
            group, retained, pending, request.user
        )

        blockers = sum(
            bool(take.weight_error(r))
            for r in retained
        )

        reports.append({
            "pk": pk,
            "anchor": group[0],
            "retained": len(retained),
            "pending": pending,
            "source": source_summary(retained),
            "governance": governance,
            "blockers": blockers,
            "eligible": bool(
                retained
                and governance["can_approve"]
                and governance["status"] != "approved"
            ),
            "detail_url": kqr.route(
                admin, "takeout_weights", group[0].pk
            ),
        })

    counts = Counter(
        r["governance"]["status"] for r in reports
    )

    reports.sort(
        key=lambda r: (
            not bool(r["blockers"]),
            not r["eligible"],
            r["anchor"].risk.no_risiko,
            r["anchor"].proposer,
        )
    )

    plans = []
    approval_token = ""
    error = ""

    if request.method == "POST":

        try:

            action = request.POST.get("action")

            if action == "simulate":

                selected = request.POST.getlist(
                    "selected"
                )

                available = {
                    r["pk"] for r in reports
                    if r["eligible"]
                }

                if (
                    not selected
                    or len(selected) > MAX_GROUPS
                    or len(selected) != len(set(selected))
                    or not set(selected).issubset(available)
                ):
                    raise ValidationError(
                        "Pilih maksimal 30 kelompok yang dapat disetujui."
                    )

                for pk in sorted(selected, key=int):

                    plans.append(prepare(
                        groups[pk],
                        request.POST.get(
                            "mode_" + pk, ""
                        ),
                        request.user
                    ))

                approval_token = issue_token(
                    request.user, profile, plans
                )

            elif action == "approve":

                ids = commit(
                    request.user,
                    profile,
                    request.POST.get(
                        "approval_token", ""
                    ),
                    request.POST.get("reason"),
                    request.POST.get("confirm") == "yes",
                )

                messages.success(
                    request,
                    f"{len(ids)} kelompok bobot "
                    "berhasil disetujui MRK."
                )

                return redirect(url)

            else:
                raise ValidationError(
                    "Aksi batch tidak valid."
                )

        except ValidationError as exc:
            error = "; ".join(exc.messages)
            plans = []
            approval_token = ""

        except DatabaseError:
            error = (
                "Database sibuk. "
                "Seluruh transaksi dibatalkan."
            )
            plans = []
            approval_token = ""

    request.current_app = admin.admin_site.name

    response = render(
        request,
        kqr.BASE + "weight_batch.html",
        {
            **kqr.ctx(
                admin,
                request,
                title="Batch Weight Approval — 2027"
            ),
            "profile_label": profile.judul,
            "url": url,
            "back_url": path + "?" + urlencode({
                "profile": profile.pk
            }),
            "reports": reports,
            "total_groups": len(reports),
            "total_kri": sum(
                len(g) for g in groups.values()
            ),
            "approved": counts["approved"],
            "pending": counts["pending"],
            "eligible": sum(
                r["eligible"] for r in reports
            ),
            "blockers": sum(
                r["blockers"] for r in reports
            ),
            "modes": list(MODES.items()),
            "plans": plans,
            "approval_token": approval_token,
            "error": error,
        }
    )

    response["Cache-Control"] = "private, no-store"

    return response
