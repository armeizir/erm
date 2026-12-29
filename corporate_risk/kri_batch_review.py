from collections import Counter, defaultdict
from copy import deepcopy
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponseBadRequest, HttpResponseNotAllowed
from django.template.response import TemplateResponse

from . import kri_workflow as wf
from . import kri_workflow_views as wv
from . import kri_profile_scope as ps
from . import kri_kqr_views as kqr
from . import kri_takeout_state as take
from . import kri_readiness_views as ready
from . import kri_metadata_proposals as metadata
from . import kri_recommendation_preview as preview
from .kri_matrix_ui import BPO_LABELS


META_FIELDS = {
    source: field
    for field, source in kqr.META.items()
}

FIELDS = {
    META_FIELDS["target_unit"]: "Satuan pengukuran",
    "yellow": "Threshold hati-hati",
    META_FIELDS["measurement_method"]: "Metode pengukuran",
    META_FIELDS["classification_note"]: "Klasifikasi Leading/Lagging",
}


def metadata_key(field):
    key = kqr.META.get(field, field)
    return "classification" if key == "classification_note" else key


def authorized(user):
    return bool(
        wf.staff(user)
        and (user.is_superuser or wf.mrk(user))
    )


def apply_preview(row, suggestions):
    candidate = deepcopy(row)
    notes = deepcopy(row.source_notes or {})

    for item in suggestions:
        name = item["field"]

        if name not in FIELDS:
            raise ValueError("Field rekomendasi tidak valid.")

        if name == "yellow":
            candidate.yellow = item["after"]
        else:
            notes[kqr.META[name]] = item["after"]

    candidate.source_notes = notes
    return candidate


def blocker_keys(row, peers):
    result = ready.severity_checks(row, peers)
    return {
        i["key"] for i in result["checks"]
        if i["state"] == "block"
    }


def dashboard(admin, request):
    if not authorized(request.user):
        raise PermissionDenied

    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    profile = ps.request_profile(request)
    scoped = wv.scope(request.user)

    rows = list(
        ps.filter_request(scoped, request)
        .select_related("risk__summary")
        .prefetch_related("agreement_items", "takeout_events")
        .order_by("risk__no_risiko", "proposer", "code")
    )

    risks = {
        str(r.risk_id):
        f"#{r.risk.no_risiko} — {r.risk.peristiwa_risiko}"
        for r in rows
    }

    bpos = sorted({
        BPO_LABELS.get(r.proposer, r.proposer)
        for r in rows
    })

    risk_filter = request.GET.get("risk", "")
    bpo_filter = request.GET.get("bpo", "")
    field_filter = request.GET.get("field", "")

    if risk_filter and risk_filter not in risks:
        raise Http404("Risiko tidak tersedia.")

    if bpo_filter and bpo_filter not in bpos:
        raise Http404("BPO tidak tersedia.")

    if field_filter and field_filter not in FIELDS:
        raise Http404("Jenis rekomendasi tidak tersedia.")

    items = []
    skipped = 0
    eligible_rows = set()

    for row in rows:
        bpo = BPO_LABELS.get(row.proposer, row.proposer)

        if risk_filter and str(row.risk_id) != risk_filter:
            continue

        if bpo_filter and bpo != bpo_filter:
            continue

        # No recommendation for excluded or locked documents.
        if (
            take.excluded(row)
            or row.agreement_items.exists()
            or not wf.can_edit(row)
        ):
            skipped += 1
            continue

        form = kqr.EditForm(row)
        suggestions = preview.recommendations(
            row, form, kqr.META
        )

        meta = metadata.propose(
            row.indicator, row.green, row.yellow, row.red
        )

        for suggestion in suggestions:
            name = suggestion["field"]

            if name not in FIELDS:
                continue

            if field_filter and name != field_filter:
                continue

            eligible_rows.add(row.pk)

            basis = (
                "Batas nominal dipertahankan; "
                "koreksi eksklusivitas batas warna."
                if name == "yellow"
                else meta.get(metadata_key(name), {}).get(
                    "basis", "Perlu konfirmasi MRK/BPO."
                )
            )

            items.append({
                **suggestion,
                "key": f"{row.pk}:{name}",
                "row": row,
                "bpo": bpo,
                "kind": FIELDS[name],
                "basis": basis,
                "selected": False,
                "detail_url": kqr.route(
                    admin,
                    "edit_draft" if admin.has_view_permission(request)
                    else "workflow_detail",
                    row.pk
                ),
            })

    by_key = {i["key"]: i for i in items}
    simulation = None
    results = []

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "simulate_all":
            selected = set(by_key)

        elif action == "simulate_selected":
            selected = set(request.POST.getlist("selected"))

            if not selected.issubset(by_key):
                return HttpResponseBadRequest(
                    "Rekomendasi berubah. Muat ulang halaman."
                )
        else:
            return HttpResponseBadRequest("Aksi tidak valid.")

        grouped = defaultdict(list)

        for item in items:
            if item["key"] in selected:
                item["selected"] = True
                grouped[item["row"].pk].append(item)

        before_count = after_count = 0

        for changes in grouped.values():
            row = changes[0]["row"]
            candidate = apply_preview(row, changes)

            before = blocker_keys(row, rows)
            after = blocker_keys(candidate, rows)

            before_count += len(before)
            after_count += len(after)

            results.append({
                "code": row.code,
                "before": len(before),
                "after": len(after),
                "resolved": sorted(before - after),
                "new": sorted(after - before),
            })

        simulation = {
            "selected": len(selected),
            "rows": len(grouped),
            "before": before_count,
            "after": after_count,
            "reduction": before_count - after_count,
            "new_blockers": sum(len(i["new"]) for i in results),
        }

    path = kqr.route(admin, "batch_review")

    query = {
        k: v for k, v in {
            "profile": profile.pk if profile else "",
            "risk": risk_filter,
            "bpo": bpo_filter,
            "field": field_filter,
        }.items() if v
    }

    counts = Counter(i["field"] for i in items)

    request.current_app = admin.admin_site.name

    context = {
        **admin.admin_site.each_context(request),
        **ps.profile_context(request),
        "title": "Batch Recommendation Review",
        "profile": profile,
        "path": path,
        "current_url": path + "?" + urlencode(query),
        "progress_url": ps.profile_url(
            kqr.route(admin, "progress"), request
        ),
        "risks": list(risks.items()),
        "bpos": bpos,
        "fields": list(FIELDS.items()),
        "risk_filter": risk_filter,
        "bpo_filter": bpo_filter,
        "field_filter": field_filter,
        "items": items,
        "total": len(items),
        "affected": len(eligible_rows),
        "skipped": skipped,
        "counts": [
            (label, counts[key])
            for key, label in FIELDS.items()
        ],
        "simulation": simulation,
        "results": results,
    }

    from . import kri_batch_apply as batch_apply

    if simulation:
        chosen = [i for i in items if i["selected"]]
        context["approval_token"] = batch_apply.issue_token(
            admin, request, profile, chosen, simulation
        )
        context["apply_url"] = kqr.route(admin, "batch_apply")

    response = TemplateResponse(
        request,
        "admin/corporate_risk/corporatekridraft/batch_review.html",
        context
    )

    response["Cache-Control"] = "private, no-store"
    return response
