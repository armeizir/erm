"""Read-only batch threshold diagnostics."""

from copy import copy
from collections import Counter
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.http import HttpResponseBadRequest
from django.shortcuts import render
from django.urls import NoReverseMatch

from . import kri_batch_review as batch
from . import kri_profile_scope as ps
from . import kri_kqr_views as kqr
from . import kri_takeout_state as take
from . import kri_workflow as wf

from .kri_inline_advice import threshold_check
from .kri_threshold_proposals import propose
from .kri_simulator import simulate, parse_number, SimError



DIRECTION_LABELS = {
    "higher": "Higher is better",
    "lower": "Lower is better",
    "unknown": "Perlu konfirmasi",
}


def infer_direction(row):
    from .kri_quality import interval

    rules = [
        interval(row.green),
        interval(row.yellow),
        interval(row.red),
    ]

    if not all(rules):
        return "unknown"

    if len({r[4] for r in rules}) != 1:
        return "unknown"

    g, y, r = rules

    def ordered(a, b):
        return (
            a[2] is not None
            and b[0] is not None
            and a[2] <= b[0]
        )

    if ordered(r, y) and ordered(y, g):
        return "higher"

    if ordered(g, y) and ordered(y, r):
        return "lower"

    return "unknown"


def normalize_unit(value):
    return " ".join(
        str(value or "").casefold().split()
    )


def sort_items(items, mode):
    priority = {
        "block": 0,
        "review": 1,
        "pass": 2,
    }

    keys = {
        "severity": lambda i: (
            priority[i["state"]], i["row"].code
        ),
        "code": lambda i: i["row"].code.casefold(),
        "unit": lambda i: (
            normalize_unit(i["unit"]), i["row"].code
        ),
        "direction": lambda i: (
            i["direction"], i["row"].code
        ),
    }

    if mode not in keys:
        raise ValueError("Sorting tidak valid.")

    return sorted(items, key=keys[mode])


def group_summary(items):
    groups = {}

    for item in items:
        unit = normalize_unit(item["unit"])
        direction = item["direction"]

        key = (unit, direction)

        group = groups.setdefault(key, {
            "unit": unit,
            "direction": direction,
            "direction_label": DIRECTION_LABELS[direction],
            "count": 0,
        })

        group["count"] += 1

    return sorted(
        groups.values(),
        key=lambda g: (
            g["unit"], g["direction"]
        )
    )


def simulate_group(items, unit, direction, low, high):

    if direction not in ("higher", "lower"):
        raise ValueError(
            "Arah harus dapat dibaca secara monoton."
        )

    if not unit:
        raise ValueError("Pilih satuan pengukuran.")

    if (
        not low or not high
        or len(low) > 32 or len(high) > 32
    ):
        raise ValueError("Domain tidak valid.")

    if parse_number(low) >= parse_number(high):
        raise ValueError(
            "Domain minimum harus lebih kecil dari maksimum."
        )

    selected = [
        i for i in items
        if normalize_unit(i["unit"]) == unit
        and i["direction"] == direction
    ]

    if not selected:
        raise ValueError(
            "Tidak ada KRI dalam kelompok terpilih."
        )

    if len(selected) > 100:
        raise ValueError(
            "Maksimal 100 KRI per simulasi. "
            "Persempit filter risiko atau BPO."
        )

    results = []

    for item in selected:

        try:
            simulation = simulate_domain(
                item["row"], item, low, high
            )

            results.append({
                "code": item["row"].code,
                "result": simulation,
                "error": "",
            })

        except (ValueError, SimError) as exc:
            results.append({
                "code": item["row"].code,
                "result": None,
                "error": str(exc),
            })

    return results


def assess(row):
    state, hint = threshold_check(row)

    proposal = None
    after = None

    if state == "block":
        candidate = propose(row.green, row.yellow, row.red)

        if candidate:
            revised = copy(row)
            revised.green = candidate["green"]
            revised.yellow = candidate["yellow"]
            revised.red = candidate["red"]

            new_state, new_hint = threshold_check(revised)

            if new_state != "block":
                proposal = candidate

                after = {
                    "state": new_state,
                    "hint": new_hint,
                }

    return {
        "state": state,
        "hint": hint,
        "proposal": proposal,
        "after": after,
    }


def simulate_domain(row, evaluation, low, high):
    unit = str(
        (row.source_notes or {}).get("target_unit") or ""
    ).strip()

    if not unit:
        raise ValueError("Satuan pengukuran belum tercatat.")

    if not low or not high:
        raise ValueError("Domain minimum dan maksimum wajib.")

    if len(low) > 32 or len(high) > 32:
        raise ValueError("Format domain tidak valid.")

    if parse_number(low) >= parse_number(high):
        raise ValueError("Minimum harus lebih kecil dari maksimum.")

    source = simulate(
        [row.green, row.yellow, row.red],
        unit, low, high, "continuous", ""
    )

    result = {
        "original_valid": source["valid"],
        "has_proposal": False,
    }

    proposal = evaluation["proposal"]

    if proposal:
        candidate = simulate(
            [
                proposal["green"],
                proposal["yellow"],
                proposal["red"],
            ],
            unit, low, high, "continuous", ""
        )

        result["has_proposal"] = True
        result["proposed_valid"] = candidate["valid"]

    return result


def dashboard(admin, request, rows):

    if not batch.authorized(request.user):
        raise PermissionDenied

    profile = ps.request_profile(request)

    if not profile:
        return HttpResponseBadRequest("Profil risiko belum dipilih.")

    active = [r for r in rows if not take.excluded(r)]

    risk_choices = {
        str(r.risk_id): str(r.risk.no_risiko)
        for r in active
    }

    bpo_choices = sorted({r.proposer for r in active})
    domain_choices = sorted({r.domain for r in active})

    risk = request.GET.get("risk", "")
    proposer = request.GET.get("proposer", "")
    domain = request.GET.get("domain", "")
    state = request.GET.get("threshold_state", "")

    if (
        (risk and risk not in risk_choices)
        or (proposer and proposer not in bpo_choices)
        or (domain and domain not in domain_choices)
        or state not in ("", "pass", "review", "block")
    ):
        return HttpResponseBadRequest("Filter threshold tidak valid.")

    items = []

    for row in active:

        if risk and str(row.risk_id) != risk:
            continue

        if proposer and row.proposer != proposer:
            continue

        if domain and row.domain != domain:
            continue

        item = assess(row)

        item.update({
            "row": row,
            "direction": infer_direction(row),
            "direction_label": DIRECTION_LABELS[
                infer_direction(row)
            ],
            "unit": (row.source_notes or {}).get("target_unit"),
            "locked": (
                row.status != "draft"
                or bool(list(row.agreement_items.all()))
                or not wf.can_edit(row)
            ),
            "detail_url": kqr.route(
                admin, "kqr_detail", row.pk
            ),
        })

        try:
            item["simulator_url"] = kqr.route(
                admin, "lab", row.pk
            )
        except NoReverseMatch:
            item["simulator_url"] = item["detail_url"]

        items.append(item)

    counts = Counter(i["state"] for i in items)

    proposal_count = sum(
        bool(i["proposal"]) for i in items
    )

    visible = [
        i for i in items
        if not state or i["state"] == state
    ]

    direction_filter = request.GET.get("direction", "")
    sort_mode = request.GET.get("sort", "severity")

    if direction_filter not in ("", "higher", "lower", "unknown"):
        return HttpResponseBadRequest("Filter arah tidak valid.")

    visible = [
        i for i in visible
        if not direction_filter
        or i["direction"] == direction_filter
    ]

    try:
        visible = sort_items(visible, sort_mode)
    except ValueError as exc:
        return HttpResponseBadRequest(str(exc))

    groups = group_summary(visible)

    selected = None
    simulation = None
    error = ""

    selected_id = request.GET.get("sim_row", "")
    low = request.GET.get("low", "")
    high = request.GET.get("high", "")

    if selected_id:

        selected = next(
            (
                i for i in visible
                if str(i["row"].pk) == selected_id
            ),
            None
        )

        if selected is None:
            return HttpResponseBadRequest(
                "KRI tidak tersedia dalam cakupan filter."
            )

        try:
            simulation = simulate_domain(
                selected["row"], selected, low, high
            )
        except (ValueError, SimError) as exc:
            error = str(exc)

    group_results = None
    group_error = ""

    group_unit = request.GET.get("group_unit", "")
    group_direction = request.GET.get("group_direction", "")
    group_low = request.GET.get("group_low", "")
    group_high = request.GET.get("group_high", "")

    if request.GET.get("group_run") == "1":
        try:
            if request.GET.get("confirm_domain") != "yes":
                raise ValueError(
                    "Konfirmasi kesesuaian domain kelompok wajib."
                )

            group_results = simulate_group(
                visible,
                group_unit,
                group_direction,
                group_low,
                group_high,
            )

        except (ValueError, SimError) as exc:
            group_error = str(exc)

    path = kqr.route(admin, "kqr")

    base = {
        "profile": profile.pk,
        "threshold_batch": "1",
        "risk": risk,
        "proposer": proposer,
        "domain": domain,
        "threshold_state": state,
        "direction": direction_filter,
        "sort": sort_mode,
    }

    from . import kri_threshold_apply as apply_service

    threshold_apply_url = (
        path + "?" + urlencode({
            "profile": profile.pk,
            "threshold_batch": "1",
            "threshold_apply": "1",
        })
        if apply_service.permitted(admin, request)
        else ""
    )

    context = {
        "threshold_apply_url": threshold_apply_url,
        **kqr.ctx(
            admin,
            request,
            title="Batch Threshold Review — 2027"
        ),
        "profile_label": profile.judul,
        "profile_id": profile.pk,
        "path": path,
        "back_url": path + "?" + urlencode({
            "profile": profile.pk,
        }),
        "base": base,
        "items": visible,
        "total": len(items),
        "active_total": len(active),
        "pass_count": counts["pass"],
        "review_count": counts["review"],
        "block_count": counts["block"],
        "proposal_count": proposal_count,
        "risk_choices": list(risk_choices.items()),
        "bpo_choices": bpo_choices,
        "domain_choices": domain_choices,
        "selected_id": selected_id,
        "selected": selected,
        "low": low,
        "high": high,
        "simulation": simulation,
        "groups": groups,
        "group_units": sorted({
            g["unit"] for g in groups if g["unit"]
        }),
        "group_results": group_results,
        "group_error": group_error,
        "group_unit": group_unit,
        "group_direction": group_direction,
        "group_low": group_low,
        "group_high": group_high,
        "error": error,
    }

    response = render(
        request,
        kqr.BASE + "threshold_batch.html",
        context
    )

    response["Cache-Control"] = "private, no-store"

    return response
