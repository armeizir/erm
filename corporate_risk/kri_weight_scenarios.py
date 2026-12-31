from collections import defaultdict
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.http import Http404, HttpResponseNotAllowed
from django.core.exceptions import ValidationError
from . import kri_takeout as governance_service
from . import kri_workflow as workflow_service
from django.template.response import TemplateResponse

from . import kri_workflow_views as wv
from . import kri_profile_scope as ps
from . import kri_takeout_state as take
from . import kri_kqr_views as kqr
from .kri_takeout_math import distribute
from .kri_matrix_ui import BPO_LABELS


def source_summary(rows, getter=take.source):
    total = Decimal("0")
    invalid = 0

    for row in rows:
        try:
            value = Decimal(str(getter(row)))

            if not value.is_finite() or not 0 <= value <= 100:
                raise InvalidOperation

            total += value

        except (InvalidOperation, ValueError, TypeError):
            invalid += 1

    return {
        "total": format(total, ".2f"),
        "invalid": invalid,
        "balanced": (
            bool(rows) and invalid == 0
            and abs(total - Decimal("100")) <= Decimal("0.000001")
        )
    }


def scenario(rows, mode):
    try:
        result = distribute(rows, mode, None)

        weights = {
            str(pk): Decimal(str(value))
            for pk, value in result.items()
        }

        if set(weights) != {str(r.pk) for r in rows}:
            raise ValueError("Keanggotaan hasil simulasi tidak lengkap.")

        if sum(weights.values()) != Decimal("100"):
            raise ValueError("Total hasil simulasi bukan 100%.")

        if any(not v.is_finite() or v < 0 for v in weights.values()):
            raise ValueError("Hasil bobot tidak valid.")

        return {
            "valid": True,
            "weights": {
                pk: format(v, ".2f")
                for pk, v in weights.items()
            },
            "total": "100.00",
            "minimum": format(min(weights.values()), ".2f"),
            "maximum": format(max(weights.values()), ".2f"),
            "error": "",
        }

    except (ValueError, InvalidOperation) as exc:
        return {
            "valid": False,
            "weights": {},
            "error": str(exc)
        }



def valid_approved_weights(weights, retained):
    if not isinstance(weights, dict) or not retained:
        return False
    if set(weights) != {str(r.pk) for r in retained}:
        return False
    try:
        values = [Decimal(str(v)) for v in weights.values()]
        return (
            all(v.is_finite() and 0 <= v <= 100 for v in values)
            and sum(values) == Decimal("100")
        )
    except (InvalidOperation, ValueError, TypeError):
        return False


def approval_status(pending, approval, signature_valid,
                    official_valid, source):
    if pending:
        return "pending", "Menunggu keputusan Take Out"
    if approval is not None and not signature_valid:
        return "stale", "Persetujuan perlu diperbarui"
    if approval is not None and not official_valid:
        return "invalid", "Bobot persetujuan tidak valid"
    if approval is not None:
        return "approved", "Disetujui MRK"
    if source["invalid"]:
        return "incomplete", "Bobot sumber belum lengkap"
    if not source["balanced"]:
        return "normalize", "Perlu normalisasi bobot"
    return "ready", "Belum disetujui MRK"


def governance_report(group, retained, pending, user):
    approval, valid = take.approval(group[0], group)

    official = bool(
        approval and
        valid_approved_weights(approval.weights, retained)
    )

    status, label = approval_status(
        pending, approval, valid, official,
        source_summary(retained)
    )

    locked_reason = ""

    try:
        governance_service.guard(group)
    except ValidationError as exc:
        locked_reason = "; ".join(exc.messages)

    return {
        "status": status,
        "label": label,
        "approval": approval,
        "official_valid": status == "approved",
        "locked_reason": locked_reason,
        "can_approve": bool(
            workflow_service.mrk(user)
            and not pending
            and not locked_reason
        ),
    }


def dashboard(admin, request):
    if request.GET.get("batch") == "1":
        from .kri_weight_batch import dashboard as batch_dashboard
        return batch_dashboard(admin, request)

    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])

    profile = ps.request_profile(request)

    rows = list(
        ps.filter_request(wv.scope(request.user), request)
        .select_related("risk__summary")
        .prefetch_related("takeout_events")
        .order_by("risk__no_risiko", "proposer", "domain", "pk")
    )

    groups = defaultdict(list)

    for row in rows:
        groups[take.group_key(row)].append(row)

    path = kqr.route(admin, "weight_scenarios")

    def link(**extra):
        query = {}
        if profile:
            query["profile"] = profile.pk
        query.update(extra)
        return path + "?" + urlencode(query)

    reports = []
    details = []
    selected = request.GET.get("group", "")
    found = False
    selected_report = None

    for group in groups.values():
        anchor = group[0]

        retained = [
            r for r in group if not take.excluded(r)
        ]

        hypothetical = [
            r for r in retained if not take.unresolved(r)
        ]

        pending = len(retained) - len(hypothetical)

        equal_before = scenario(retained, "equal")
        prop_before = scenario(retained, "proportional")

        equal_after = scenario(hypothetical, "equal")
        prop_after = scenario(hypothetical, "proportional")

        report = {
            "label": (
                f"#{anchor.risk.no_risiko} — "
                f"{anchor.risk.peristiwa_risiko}"
            ),
            "bpo": BPO_LABELS.get(anchor.proposer, anchor.proposer),
            "domain": anchor.get_domain_display(),
            "count": len(group),
            "retained": len(retained),
            "pending": pending,
            "hypothetical": len(hypothetical),
            "source": source_summary(retained),
            "governance": governance_report(
                group, retained, pending, request.user
            ),
            "effective": source_summary(retained, take.effective),
            "equal_before": equal_before,
            "prop_before": prop_before,
            "equal_after": equal_after,
            "prop_after": prop_after,
            "detail_url": link(group=anchor.pk),
            "approval_url": kqr.route(
                admin, "takeout_weights", anchor.pk
            ),
        }

        reports.append(report)

        if selected == str(anchor.pk):
            found = True
            selected_report = report

            for r in group:
                pk = str(r.pk)

                details.append({
                    "row": r,
                    "state": take.label(r)
                             if take.proposed(r)
                             else "Dipertahankan",
                    "source": take.source(r),
                    "effective": take.effective(r),
                    "equal_before": equal_before["weights"].get(pk, "—"),
                    "prop_before": prop_before["weights"].get(pk, "—"),
                    "equal_after": equal_after["weights"].get(pk, "—"),
                    "prop_after": prop_after["weights"].get(pk, "—"),
                })

    if selected and not found:
        raise Http404("Kelompok tidak tersedia dalam cakupan akses.")

    request.current_app = admin.admin_site.name

    context = {
        **admin.admin_site.each_context(request),
        **ps.profile_context(request),
        "title": "Dashboard Review Pembobotan KRI",
        "profile": profile,
        "path": path,
        "reports": reports,
        "details": details,
        "selected": selected,
        "selected_report": selected_report,
        "clear_url": link(),
        "batch_url": link(batch="1") if workflow_service.mrk(request.user) else "",

        "group_count": len(reports),
        "approved_groups": sum(
            r["governance"]["status"] == "approved"
            for r in reports
        ),
        "pending_groups": sum(
            r["governance"]["status"] == "pending"
            for r in reports
        ),
        "review_groups": sum(
            r["governance"]["status"] not in ("approved", "pending")
            for r in reports
        ),
        "total": len(rows),
        "retained": sum(r["retained"] for r in reports),
        "pending": sum(r["pending"] for r in reports),
        "hypothetical": sum(r["hypothetical"] for r in reports),
        "progress_url": ps.profile_url(
            kqr.route(admin, "progress"), request
        ),
    }

    response = TemplateResponse(
        request,
        "admin/corporate_risk/corporatekridraft/weight_scenarios.html",
        context
    )

    response["Cache-Control"] = "private, no-store"
    return response
