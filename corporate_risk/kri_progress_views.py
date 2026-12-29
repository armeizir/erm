from collections import Counter, defaultdict
from urllib.parse import urlencode

from django.apps import apps
from django.http import Http404, HttpResponseNotAllowed
from django.template.response import TemplateResponse

from . import kri_workflow as wf
from . import kri_workflow_views as wv
from . import kri_takeout_state as take
from . import kri_readiness_views as ready
from . import kri_profile_scope as ps
from . import kri_kqr_views as kqr
from .kri_matrix_ui import BPO_LABELS


def summarize(items):
    active = [i for i in items if not i["excluded"]]
    verified = sum(i["verified"] for i in active)

    return {
        "total": len(items),
        "active": len(active),
        "draft": sum(i["state"] == "Draft" for i in active),
        "verified": verified,
        "blocked": sum(i["quality"] == "block" for i in active),
        "review": sum(i["quality"] == "review" for i in active),
        "ready": sum(i["quality"] == "ready" for i in active),
        "takeout_pending": sum(
            i["takeout"] in ("pending", "clarification")
            for i in items
        ),
        "takeout_total": sum(
            i["takeout"] != "none" for i in items
        ),
        "excluded": len(items) - len(active),
        "ba": sum(i["ba"] for i in active),
        "evidence": sum(i["evidence"] for i in active),
        "progress": round(100 * verified / len(active), 1)
                    if active else None,
    }


def dashboard(admin, request):
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])

    # Existing official authorization; no independent permission bypass.
    scoped = wv.scope(request.user)
    profile = ps.request_profile(request)

    rows = list(
        ps.filter_request(scoped, request)
        .select_related("risk__summary")
        .prefetch_related("agreement_items", "takeout_events")
        .order_by("risk__no_risiko", "proposer", "code")
    )

    available, states = ready.workflow_map(rows)

    model = apps.get_model("corporate_risk", "KRIReviewWorkflow")
    choices = dict(model._meta.get_field("state").flatchoices)

    verified_keys = set(choices) & {"verified", "mrk_verified"}

    if len(verified_keys) != 1:
        raise RuntimeError(
            "Konfirmasi state verifikasi resmi: " + str(choices)
        )

    verified_key = verified_keys.pop()

    workflows = {
        w.kri_id: w for w in model.objects.filter(
            kri_id__in=[r.pk for r in rows]
        )
    }

    ba_states = {
        "Pending BA",
        "Bukti BA tercatat",
        "BA historis — bukti tercatat",
        "BA historis — menunggu bukti",
    }

    evidence_states = {
        "Bukti BA tercatat",
        "BA historis — bukti tercatat",
    }

    items = []
    risks = defaultdict(list)
    bpos = defaultdict(list)

    for row in rows:
        takestate = take.state(row)
        excluded = take.excluded(row)
        state = take.label(row) if excluded else states[row.pk]
        workflow = workflows.get(row.pk)

        verified = bool(
            not excluded and workflow
            and workflow.state == verified_key
            and workflow.subject_hash == wf.subject(row)
        )

        quality = "-"

        if not excluded:
            checks = ready.severity_checks(row, rows)["checks"]
            levels = {check["state"] for check in checks}

            if "block" in levels:
                quality = "block"
            elif "review" in levels:
                quality = "review"
            else:
                quality = "ready"

        bpo = BPO_LABELS.get(row.proposer, row.proposer)

        item = {
            "row": row,
            "state": state,
            "bpo": bpo,
            "takeout": takestate,
            "excluded": excluded,
            "verified": verified,
            "quality": quality,
            "ba": state in ba_states,
            "evidence": state in evidence_states,
            "workflow_url": kqr.route(
                admin, "workflow_detail", row.pk
            ),
        }

        items.append(item)
        risks[row.risk_id].append(item)
        bpos[bpo].append(item)

    path = kqr.route(admin, "progress")

    def link(**params):
        query = {}
        if profile:
            query["profile"] = profile.pk
        query.update(params)
        return path + ("?" + urlencode(query) if query else "")

    risk_groups = []
    for pk, group in risks.items():
        risk = group[0]["row"].risk
        risk_groups.append({
            **summarize(group),
            "label": f"#{risk.no_risiko} — {risk.peristiwa_risiko}",
            "url": link(risk=pk)
        })

    bpo_groups = [
        {
            **summarize(group),
            "label": name,
            "url": link(bpo=name),
        }
        for name, group in sorted(bpos.items())
    ]

    selected_risk = request.GET.get("risk", "")
    selected_bpo = request.GET.get("bpo", "")

    if selected_risk and selected_risk not in {
        str(pk) for pk in risks
    }:
        raise Http404("Risiko tidak tersedia dalam cakupan akses.")

    if selected_bpo and selected_bpo not in bpos:
        raise Http404("BPO tidak tersedia dalam cakupan akses.")

    worklist = [
        i for i in items
        if (not selected_risk
            or str(i["row"].risk_id) == selected_risk)
        and (not selected_bpo or i["bpo"] == selected_bpo)
    ] if selected_risk or selected_bpo else []

    request.current_app = admin.admin_site.name

    context = {
        **admin.admin_site.each_context(request),
        **ps.profile_context(request),
        "title": "KRI Review Progress",
        "profile": profile,
        "stats": summarize(items),
        "risk_groups": risk_groups,
        "bpo_groups": bpo_groups,
        "risk_count": len(risks),
        "bpo_count": len(bpos),
        "state_counts": sorted(Counter(
            i["state"] for i in items if not i["excluded"]
        ).items()),
        "path": path,
        "clear_url": link(),
        "worklist": worklist,
        "has_selection": bool(selected_risk or selected_bpo),
        "workflow_url": ps.profile_url(
            kqr.route(admin, "workflow"), request
        ),
        "quality_url": ps.profile_url(
            kqr.route(admin, "kqr"), request
        ),
        "takeout_url": ps.profile_url(
            kqr.route(admin, "takeout"), request
        ),
        "batch_review_url": ps.profile_url(
            kqr.route(admin, "batch_review"), request
        ) if request.user.is_superuser or wf.mrk(request.user) else "",
        "weight_scenarios_url": ps.profile_url(
            kqr.route(admin, "weight_scenarios"), request
        ),
        "available": available,
    }

    response = TemplateResponse(
        request,
        "admin/corporate_risk/corporatekridraft/progress.html",
        context,
    )
    response["Cache-Control"] = "private, no-store"
    return response
