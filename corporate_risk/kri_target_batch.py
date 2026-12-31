"""Read-only target review and explicit target simulation."""

from copy import copy
from collections import Counter
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.http import HttpResponseBadRequest
from django.shortcuts import render

from . import kri_batch_review as batch
from . import kri_profile_scope as ps
from . import kri_kqr_views as kqr
from . import kri_takeout_state as take
from . import kri_workflow as wf

from .kri_quality import target_check
from .kri_inline_advice import threshold_check
from .kri_threshold_batch import infer_direction, DIRECTION_LABELS


LABELS = {
    "inside": "Selaras dengan hijau",
    "outside": "Di luar hijau",
    "manual": "Perlu konfirmasi",
    "missing": "Target belum diisi",
}


def simulate_target(row, target, reference):

    target = str(target or "").strip()
    reference = str(reference or "").strip()

    if not target or len(target) > 100:
        raise ValueError(
            "Target wajib, maksimal 100 karakter."
        )

    if not reference or len(reference) > 300:
        raise ValueError(
            "Referensi target wajib, maksimal 300 karakter."
        )

    candidate = copy(row)

    candidate.source_notes = {
        **(row.source_notes or {}),
        "target": target,
    }

    before = target_check(row)
    after = target_check(candidate)

    return {
        "before": before,
        "after": after,
        "target": target,
        "reference": reference,
        "after_label": LABELS[after["reason"]],
    }


def dashboard(admin, request, rows):

    if not batch.authorized(request.user):
        raise PermissionDenied

    profile = ps.request_profile(request)

    if not profile:
        return HttpResponseBadRequest(
            "Profil risiko belum dipilih."
        )

    from . import kri_target_apply as target_apply

    can_apply = target_apply.permitted(admin, request)

    if (
        request.method == "POST"
        and request.POST.get("action") == "approve_target"
    ):
        return target_apply.apply(admin, request, profile)

    active = [
        row for row in rows
        if not take.excluded(row)
    ]

    risks = {
        str(row.risk_id): str(row.risk.no_risiko)
        for row in active
    }

    proposers = sorted({r.proposer for r in active})
    domains = sorted({r.domain for r in active})

    risk = request.GET.get("risk", "")
    proposer = request.GET.get("proposer", "")
    domain = request.GET.get("domain", "")
    reason = request.GET.get("target_reason", "")

    if (
        (risk and risk not in risks)
        or (proposer and proposer not in proposers)
        or (domain and domain not in domains)
        or (reason and reason not in LABELS)
    ):
        return HttpResponseBadRequest(
            "Filter target tidak valid."
        )

    items = []

    for row in active:

        if risk and str(row.risk_id) != risk:
            continue

        if proposer and row.proposer != proposer:
            continue

        if domain and row.domain != domain:
            continue

        result = target_check(row)
        notes = row.source_notes or {}

        threshold_state, _ = threshold_check(row)

        items.append({
            **result,
            "row": row,
            "label": LABELS[result["reason"]],
            "target": notes.get("target"),
            "unit": notes.get("target_unit"),
            "direction": DIRECTION_LABELS[
                infer_direction(row)
            ],
            "threshold_state": threshold_state,
            "locked": (
                row.status != "draft"
                or bool(list(row.agreement_items.all()))
                or not wf.can_edit(row)
            ),
            "detail_url": kqr.route(
                admin, "kqr_detail", row.pk
            )
        })

    counts = Counter(
        item["reason"] for item in items
    )

    priority = {
        "outside": 0,
        "missing": 1,
        "manual": 2,
        "inside": 3,
    }

    visible = sorted(
        [
            i for i in items
            if not reason or i["reason"] == reason
        ],
        key=lambda i: (
            priority[i["reason"]],
            i["row"].code
        )
    )

    simulations = []
    approval_token = ""
    error = ""

    if request.method == "POST":

        selected = request.POST.getlist("selected")

        available = {
            str(i["row"].pk): i
            for i in visible
            if not i["locked"]
        }

        if (
            not selected
            or len(selected) > 100
            or len(selected) != len(set(selected))
            or not set(selected).issubset(available)
        ):
            return HttpResponseBadRequest(
                "Pilihan KRI tidak valid atau terkunci."
            )

        try:
            for pk in selected:

                item = available[pk]

                result = simulate_target(
                    item["row"],
                    request.POST.get("target_" + pk),
                    request.POST.get("reference_" + pk),
                )

                simulations.append({
                    **result,
                    "code": item["row"].code,
                    "before_label": item["label"],
                    "before_target": item["target"],
                    "before_reference": (
                        item["row"].source_notes or {}
                    ).get("target_reference"),
                })

        except ValueError as exc:
            error = str(exc)
            simulations = []

    if (
        request.method == "POST"
        and request.POST.get("action") == "prepare_target"
        and simulations
        and not error
    ):

        from django.core.exceptions import ValidationError

        try:

            approval_token = target_apply.issue_token(
                admin,
                request,
                profile,
                [
                    {
                        "pk": pk,
                        "target": request.POST.get("target_" + pk),
                        "reference": request.POST.get(
                            "reference_" + pk
                        ),
                    }
                    for pk in selected
                ],
                expected={
                    pk: target_apply.fingerprint(
                        available[pk]["row"]
                    )
                    for pk in selected
                },
            )

        except ValidationError as exc:
            error = "; ".join(exc.messages)

    path = kqr.route(admin, "kqr")

    base = {
        "profile": profile.pk,
        "target_batch": "1",
        "risk": risk,
        "proposer": proposer,
        "domain": domain,
        "target_reason": reason,
    }

    response = render(
        request,
        kqr.BASE + "target_batch.html",
        {
            **kqr.ctx(
                admin, request,
                title="Batch Target vs Hijau Review — 2027"
            ),
            "profile_label": profile.judul,
            "path": path,
            "back_url": path + "?" + urlencode({
                "profile": profile.pk
            }),
            "current_url": path + "?" + urlencode(base),
            "base": base,
            "risks": list(risks.items()),
            "proposers": proposers,
            "domains": domains,
            "labels": list(LABELS.items()),
            "total": len(items),
            "counts": [
                (LABELS[key], counts[key])
                for key in LABELS
            ],
            "items": visible,
            "simulations": simulations,
            "approval_token": approval_token,
            "can_apply": can_apply,
            "error": error,
        }
    )

    response["Cache-Control"] = "private, no-store"

    return response
