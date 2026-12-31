"""Read-only BPO readiness based on existing KRI governance."""

from collections import Counter
from fractions import Fraction
from io import BytesIO
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.http import (
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseNotAllowed,
)
from django.shortcuts import render

from . import kri_profile_scope as ps
from . import kri_takeout_state as take
from . import kri_workflow as wf
from . import kri_kqr_views as kqr
from . import kri_unit_apply as unit
from . import kri_target_apply as target
from . import kri_batch_review as batch
from .kri_quality import severity_checks, target_check


DOCUMENT_FIELDS = (
    "category",
    "indicator",
    "frequency",
    "pic",
    "evidence",
    "target_unit",
    "measurement_method",
    "classification",
    "risk",
)

METRICS = (
    "total",
    "document_complete",
    "without_blocker",
    "without_findings",
    "blockers",
    "reviews",
    "unit_complete",
    "unit_missing",
    "unit_eligible",
    "method_complete",
    "classification_complete",
    "threshold_pass",
    "threshold_review",
    "threshold_block",
    "target_missing",
    "target_inside",
    "target_outside",
    "target_manual",
    "weight_groups",
    "weight_approved",
    "weight_blocker",
    "takeout_pending",
    "ba_recorded",
    "ba_eligible",
    "monitor_setup",
)


def pct(value, total):
    return round(100 * value / total, 2) if total else 0.0


def new_metrics():
    return {key: 0 for key in METRICS}


def add_percentages(item):
    item["document_pct"] = pct(
        item["document_complete"],
        item["total"],
    )

    item["quality_pct"] = pct(
        item["without_blocker"],
        item["total"],
    )

    item["verified_quality_pct"] = pct(
        item["without_findings"],
        item["total"],
    )

    item["ba_pct"] = pct(
        item["ba_recorded"],
        item["total"],
    )

    item["unit_pct"] = pct(
        item["unit_complete"],
        item["total"],
    )

    return item


def quality_ratio(item):
    return Fraction(
        item["without_blocker"],
        item["total"] or 1,
    )


def rank_items(items):
    ordered = sorted(
        items,
        key=lambda item: (
            -quality_ratio(item),
            item["bpo"],
        ),
    )

    previous = None
    rank = 0

    for position, item in enumerate(ordered, 1):
        ratio = quality_ratio(item)

        if ratio != previous:
            rank = position

        item["rank"] = rank
        previous = ratio

    return ordered


def build_report(rows, year, monitor_ids):
    active = [
        row for row in rows
        if not take.excluded(row)
    ]

    groups = {}
    bpos = {}
    issues = {}

    for row in active:
        bpo = str(row.proposer or "")

        item = bpos.setdefault(
            bpo, {"bpo": bpo, **new_metrics()}
        )

        item["total"] += 1

        quality = severity_checks(row, rows)

        states = {
            check["key"]: check["state"]
            for check in quality["checks"]
        }

        blockers = sum(
            state == "block"
            for state in states.values()
        )

        reviews = sum(
            state == "review"
            for state in states.values()
        )

        item["blockers"] += blockers
        item["reviews"] += reviews

        item["without_blocker"] += not blockers

        item["without_findings"] += (
            not blockers and not reviews
        )

        item["document_complete"] += all(
            states.get(key) == "pass"
            for key in DOCUMENT_FIELDS
        )

        item["unit_complete"] += (
            states.get("target_unit") == "pass"
        )

        if states.get("target_unit") != "pass":
            item["unit_missing"] += 1

            try:
                unit.guard(row)
            except ValidationError:
                pass
            else:
                item["unit_eligible"] += 1

        item["method_complete"] += (
            states.get("measurement_method") == "pass"
        )

        item["classification_complete"] += (
            states.get("classification") == "pass"
        )

        threshold_state = states.get("threshold")

        if threshold_state in ("pass", "review", "block"):
            item[
                "threshold_" + threshold_state
            ] += 1

        target_state = target_check(row)["reason"]

        if target_state in (
            "missing", "inside", "outside", "manual"
        ):
            item[
                "target_" + target_state
            ] += 1

        item["takeout_pending"] += bool(
            take.unresolved(row)
        )

        item["weight_blocker"] += (
            states.get("group_weight") == "block"
        )

        key = take.group_key(row)

        if key not in groups:
            approval, valid = take.approval(row)

            groups[key] = {
                "bpo": bpo,
                "approved": bool(approval and valid),
            }

        if row.agreement_items.exists():
            item["ba_recorded"] += 1

        elif str(year) == "2027":
            item["ba_eligible"] += not bool(
                wf.ba_error(row)
            )

        item["monitor_setup"] += row.pk in monitor_ids

        for check in quality["checks"]:
            state = check["state"]

            if state not in ("block", "review"):
                continue

            issue_key = (bpo, check["key"])

            issue = issues.setdefault(
                issue_key,
                {
                    "bpo": bpo,
                    "key": check["key"],
                    "label": check["label"],
                    "block": 0,
                    "review": 0,
                },
            )

            issue[state] += 1

    for group in groups.values():
        item = bpos[group["bpo"]]

        item["weight_groups"] += 1
        item["weight_approved"] += group["approved"]

    items = rank_items([
        add_percentages(item)
        for item in bpos.values()
    ])

    totals = new_metrics()

    for item in items:
        for key in METRICS:
            totals[key] += item[key]

    add_percentages(totals)

    assert totals["total"] == len(active)

    assert (
        totals["unit_complete"]
        + totals["unit_missing"]
        == totals["total"]
    )

    assert (
        totals["threshold_pass"]
        + totals["threshold_review"]
        + totals["threshold_block"]
        == totals["total"]
    )

    assert totals["without_findings"] <= totals["without_blocker"]

    return {
        "items": items,
        "totals": totals,
        "excluded": len(rows) - len(active),
        "issues": sorted(
            issues.values(),
            key=lambda issue: (
                -issue["block"],
                -issue["review"],
                issue["bpo"],
                issue["key"],
            ),
        ),
    }


def export_xlsx(report):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()

    summary = workbook.active
    summary.title = "Readiness BPO"

    columns = (
        ("Ranking", "rank"),
        ("BPO", "bpo"),
        ("Total KRI", "total"),
        ("Dokumen lengkap", "document_complete"),
        ("Tanpa blocker", "without_blocker"),
        ("Quality readiness (%)", "quality_pct"),
        ("Tanpa seluruh temuan", "without_findings"),
        ("Jumlah temuan wajib", "blockers"),
        ("Jumlah temuan review", "reviews"),
        ("Satuan tersedia", "unit_complete"),
        ("Satuan belum tersedia", "unit_missing"),
        ("Metode lengkap", "method_complete"),
        ("Klasifikasi lengkap", "classification_complete"),
        ("Threshold lolos", "threshold_pass"),
        ("Threshold review", "threshold_review"),
        ("Threshold blocker", "threshold_block"),
        ("Target belum tersedia", "target_missing"),
        ("Target selaras hijau", "target_inside"),
        ("Target di luar hijau", "target_outside"),
        ("Target perlu konfirmasi", "target_manual"),
        ("Kelompok bobot", "weight_groups"),
        ("Bobot kelompok disetujui", "weight_approved"),
        ("KRI dengan blocker bobot", "weight_blocker"),
        ("Pending take out", "takeout_pending"),
        ("BA tercatat", "ba_recorded"),
        ("Lolos gate BA", "ba_eligible"),
        ("Monitoring setup", "monitor_setup"),
    )

    def safe(value):
        if isinstance(value, str):
            if value.lstrip().startswith(("=", "+", "-", "@")):
                return "'" + value
        return value

    summary.append([
        label for label, key in columns
    ])

    for item in report["items"]:
        summary.append([
            safe(item.get(key, ""))
            for label, key in columns
        ])

    if report.get("totals"):
        total = {
            **report["totals"],
            "rank": "",
            "bpo": "TOTAL",
        }

        summary.append([
            safe(total.get(key, ""))
            for label, key in columns
        ])

    details = workbook.create_sheet("Temuan per BPO")

    details.append([
        "BPO",
        "Komponen",
        "Temuan wajib",
        "Temuan review",
    ])

    for issue in report["issues"]:
        details.append([
            safe(issue["bpo"]),
            safe(issue["label"]),
            issue["block"],
            issue["review"],
        ])

    info = workbook.create_sheet("Informasi")

    info.append(["Komponen", "Keterangan"])

    info.append([
        "Profil Risiko",
        safe(report.get("profile_title", "")),
    ])

    info.append([
        "Quality Readiness",
        "KRI bebas temuan wajib / KRI aktif x 100%",
    ])

    info.append([
        "Kelengkapan Dokumen",
        "Seluruh komponen dokumen wajib lolos pemeriksaan",
    ])

    info.append([
        "BA Readiness",
        "Mengikuti gate workflow dan governance existing",
    ])

    info.append([
        "Target",
        "Referensi harus dikonfirmasi; tidak diisi otomatis",
    ])

    info.append([
        "KRI dikeluarkan",
        report.get("excluded", 0),
    ])

    for sheet in workbook.worksheets:
        sheet.freeze_panes = "C2"
        sheet.auto_filter.ref = sheet.dimensions

        for cell in sheet[1]:
            cell.font = Font(
                bold=True,
                color="FFFFFF",
            )

            cell.fill = PatternFill(
                "solid",
                fgColor="255969",
            )

        for column in sheet.columns:
            width = max(
                len(str(cell.value or ""))
                for cell in column
            )

            sheet.column_dimensions[
                get_column_letter(column[0].column)
            ].width = min(max(width + 3, 14), 45)

    stream = BytesIO()
    workbook.save(stream)

    return stream.getvalue()


def dashboard(admin, request, rows):
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])

    profile = ps.request_profile(request)

    if not profile:
        return HttpResponseBadRequest(
            "Profil risiko belum dipilih."
        )

    # Preserve the profile and role scope of the original
    # Quality & Readiness Dashboard.
    rows = [
        row for row in rows
        if row.risk.summary_id == profile.pk
    ]

    monitor_ids = set(
        target.KRIMonitorSetup.objects.filter(
            kri_id__in=[row.pk for row in rows]
        ).values_list("kri_id", flat=True)
    )

    report = build_report(
        rows, profile.tahun, monitor_ids
    )

    report["profile_title"] = profile.judul

    sorting = request.GET.get("sort", "readiness")

    if sorting == "bpo":
        report["items"].sort(
            key=lambda item: item["bpo"]
        )

    elif sorting == "blockers":
        report["items"].sort(
            key=lambda item: (
                -item["blockers"],
                item["bpo"],
            )
        )

    elif sorting != "readiness":
        return HttpResponseBadRequest(
            "Sorting tidak valid."
        )

    if request.GET.get("export") == "xlsx":
        response = HttpResponse(
            export_xlsx(report),
            content_type=(
                "application/vnd.openxmlformats-"
                "officedocument.spreadsheetml.sheet"
            ),
        )

        response["Content-Disposition"] = (
            'attachment; filename="PRISMA-KRI-BPO-Readiness.xlsx"'
        )

        response["Cache-Control"] = "private, no-store"

        return response

    base = kqr.route(admin, "kqr")

    def link(**params):
        query = {
            "profile": profile.pk,
            **params,
        }

        return base + "?" + urlencode(query)

    for item in report["items"]:
        bpo = item["bpo"]

        item["detail_url"] = link(proposer=bpo)

        item["unit_url"] = (
            link(unit_apply=1, proposer=bpo)
            if unit.permitted(admin, request)
            else ""
        )

        item["threshold_url"] = (
            link(threshold_batch=1, proposer=bpo)
            if batch.authorized(request.user)
            else ""
        )

        item["target_url"] = (
            link(target_batch=1, proposer=bpo)
            if batch.authorized(request.user)
            else ""
        )

    context = kqr.ctx(
        admin,
        request,
        title="KRI Readiness Monitoring per BPO",
        profile=profile,
        report=report,
        sorting=sorting,
        back_url=link(),
        export_url=link(
            bpo_readiness=1,
            sort=sorting,
            export="xlsx",
        ),
    )

    response = render(
        request,
        kqr.BASE + "bpo_readiness.html",
        context,
    )

    response["Cache-Control"] = "private, no-store"

    return response
