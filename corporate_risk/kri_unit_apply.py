"""Batch completion of missing KRI measurement units."""

import hashlib
import json
from copy import copy, deepcopy
from uuid import uuid4
from urllib.parse import urlencode

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.shortcuts import render
from django.http import HttpResponseBadRequest
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect

from . import kri_target_apply as target
from . import kri_batch_apply as existing
from . import kri_profile_scope as ps
from . import kri_takeout_state as take
from . import kri_kqr_views as kqr

from .kri_metadata_proposals import propose, explicit_unit
from .kri_inline_advice import threshold_check


SALT = "prisma.kri.unit.approval.v1"
MAX_AGE = 900
MAX_ITEMS = 50


def permitted(admin, request):
    return target.permitted(admin, request)


def notes_for(row):
    notes = row.source_notes or {}
    if not isinstance(notes, dict):
        raise ValidationError("Metadata KRI tidak valid.")
    return notes


def current_unit(row):
    return str(
        notes_for(row).get("target_unit") or ""
    ).strip()


def normalize_unit(value):
    value = " ".join(str(value or "").split())

    if not value or len(value) > 50:
        raise ValidationError(
            "Satuan wajib diisi, maksimal 50 karakter."
        )

    aliases = {
        "%": "%",
        "persen": "%",
        "percentage": "%",
        "mw": "MW",
        "mwh": "MWh",
        "kw": "kW",
        "kwh": "kWh",
        "mva": "MVA",
        "kva": "kVA",
        "rp": "Rp",
    }

    return aliases.get(value.casefold(), value)


def recommendation(row):
    result = propose(
        row.indicator,
        row.green,
        row.yellow,
        row.red,
    ).get("target_unit")

    if result:
        return {
            "value": normalize_unit(result["value"]),
            "basis": result["basis"],
        }

    return {
        "value": "",
        "basis": "Perlu konfirmasi satuan dan referensi BPO/MRK.",
    }


def guard(row):
    if take.excluded(row):
        raise ValidationError("KRI sudah dikeluarkan.")

    target.guard(row)

    if current_unit(row):
        raise ValidationError(
            "Satuan sudah tersedia. Gunakan review individual."
        )

    notes = notes_for(row)

    if notes.get("target") not in (None, ""):
        raise ValidationError(
            "Target telah tercatat. Perlu review individual."
        )

    for key, value in notes.items():
        if not value:
            continue

        key = str(key).casefold()

        if (
            key == "threshold_domain"
            or (
                "domain" in key
                and "approv" in key
            )
        ):
            raise ValidationError(
                "Domain telah tercatat. Perlu review individual."
            )


def validate_unit(row, unit):
    unit = normalize_unit(unit)

    thresholds = [
        str(row.green or ""),
        str(row.yellow or ""),
        str(row.red or ""),
    ]

    explicit = {
        normalize_unit(value).casefold()
        for raw in thresholds
        if (value := explicit_unit(raw))
    }

    if len(explicit) > 1:
        raise ValidationError(
            "Satuan threshold saling bertentangan."
        )

    if explicit and unit.casefold() not in explicit:
        raise ValidationError(
            "Satuan tidak sesuai bukti eksplisit threshold."
        )

    if any("%" in raw for raw in thresholds) and unit != "%":
        raise ValidationError(
            "Threshold mengandung persen. Periksa konsistensinya."
        )

    return unit


def prepare(row, raw_unit, raw_reference):
    guard(row)

    unit = validate_unit(row, raw_unit)

    reference = str(raw_reference or "").strip()

    if not reference or len(reference) > 300:
        raise ValidationError(
            "Referensi satuan wajib, maksimal 300 karakter."
        )

    candidate = copy(row)
    candidate.source_notes = deepcopy(notes_for(row))

    candidate.source_notes["target_unit"] = unit
    candidate.source_notes["target_unit_reference"] = reference

    changes = [
        {
            "field": key,
            "before": notes_for(row).get(key),
            "after": candidate.source_notes[key],
        }
        for key in ("target_unit", "target_unit_reference")
        if notes_for(row).get(key) != candidate.source_notes[key]
    ]

    return {
        "row": row,
        "candidate": candidate,
        "unit": unit,
        "reference": reference,
        "changes": changes,
        "before_quality": threshold_check(row)[0],
        "after_quality": threshold_check(candidate)[0],
    }


def scope_digest(rows):
    values = [
        [r.pk, target.fingerprint(r)]
        for r in sorted(rows, key=lambda x: x.pk)
    ]

    raw = json.dumps(values, sort_keys=True, default=str)

    return hashlib.sha256(raw.encode()).hexdigest()


def compare_blockers(rows, plans):
    before = existing.all_blockers(rows)

    replacements = {
        p["row"].pk: p["candidate"]
        for p in plans
    }

    candidates = [
        replacements.get(row.pk, row)
        for row in rows
    ]

    after = existing.all_blockers(candidates)

    if set(before) != set(after):
        raise ValidationError(
            "Cakupan KRI berubah."
        )

    if any(after[pk] - before[pk] for pk in before):
        raise ValidationError(
            "Usulan menghasilkan blocker baru."
        )

    return before, after


def collect(rows, entries):
    if not entries or len(entries) > MAX_ITEMS:
        raise ValidationError("Jumlah pilihan tidak valid.")

    by_id = {str(r.pk): r for r in rows}
    keys = [str(e["id"]) for e in entries]

    if len(keys) != len(set(keys)):
        raise ValidationError("Pilihan KRI duplikat.")

    if not set(keys).issubset(by_id):
        raise ValidationError("KRI di luar cakupan profil.")

    return [
        prepare(
            by_id[str(e["id"])],
            e["unit"],
            e["reference"],
        )
        for e in entries
    ]


def preview(admin, request, profile, entries):
    if not permitted(admin, request):
        raise PermissionDenied

    rows = target.scope_rows(request.user, profile)

    plans = collect(rows, entries)

    before, after = compare_blockers(rows, plans)

    token = signing.dumps({
        "actor": str(request.user.pk),
        "profile": profile.pk,
        "digest": scope_digest(rows),
        "entries": entries,
    }, salt=SALT, compress=True)

    return {
        "plans": plans,
        "token": token,
        "before": sum(map(len, before.values())),
        "after": sum(map(len, after.values())),
    }


def persist(plan, user, reason, batch_id):
    old = plan["row"]
    obj = plan["candidate"]

    notes = obj.source_notes

    revision = int(notes.get("draft_revision", 0)) + 1
    history = list(notes.get("draft_history", []))

    history.append({
        "revision": revision,
        "actor": user.get_username(),
        "actor_id": user.pk,
        "at": timezone.now().isoformat(),
        "reason": reason,
        "changes": plan["changes"],
        "batch_id": batch_id,
        "source": "batch_unit_apply",
    })

    notes["draft_revision"] = revision
    notes["draft_history"] = history

    missing = [
        f for f in (
            "category", "frequency", "pic", "evidence"
        )
        if not getattr(old, f)
        and getattr(old, f) == getattr(obj, f)
    ]

    obj.full_clean(exclude=missing)
    obj.save(update_fields=["source_notes"])


@transaction.atomic
def commit(admin, request, profile, raw_token, reason, confirmed):
    if not permitted(admin, request):
        raise PermissionDenied

    if not confirmed:
        raise ValidationError("Konfirmasi persetujuan wajib.")

    reason = str(reason or "").strip()

    if not reason or len(reason) > 1000:
        raise ValidationError(
            "Alasan persetujuan wajib, maksimal 1000 karakter."
        )

    try:
        payload = signing.loads(
            raw_token,
            salt=SALT,
            max_age=MAX_AGE,
        )
    except signing.BadSignature:
        raise ValidationError(
            "Simulasi tidak valid atau kedaluwarsa."
        ) from None

    if payload["actor"] != str(request.user.pk):
        raise PermissionDenied

    if payload["profile"] != profile.pk:
        raise ValidationError("Profil simulasi berbeda.")

    rows = target.scope_rows(
        request.user,
        profile,
        lock=True,
    )

    if scope_digest(rows) != payload["digest"]:
        raise ValidationError(
            "Data berubah. Lakukan simulasi ulang."
        )

    plans = collect(rows, payload["entries"])

    before, expected = compare_blockers(rows, plans)

    untouched = {
        r.pk: kqr.token(r)
        for r in rows
        if r.pk not in {
            p["row"].pk for p in plans
        }
    }

    batch_id = uuid4().hex

    for plan in plans:
        persist(
            plan,
            request.user,
            reason,
            batch_id,
        )

    fresh = target.scope_rows(request.user, profile)
    actual = existing.all_blockers(fresh)

    if actual != expected:
        raise ValidationError(
            "Hasil aktual berbeda dari simulasi. Batch dibatalkan."
        )

    by_id = {r.pk: r for r in fresh}

    for pk, previous_token in untouched.items():
        if (
            pk not in by_id
            or kqr.token(by_id[pk]) != previous_token
        ):
            raise ValidationError(
                "KRI di luar pilihan berubah. Batch dibatalkan."
            )

    for plan in plans:
        saved = by_id[plan["row"].pk]
        candidate = plan["candidate"]

        if kqr.token(saved) != kqr.token(candidate):
            raise ValidationError(
                "Integritas data tidak sesuai. Batch dibatalkan."
            )

    return {
        "count": len(plans),
        "batch_id": batch_id,
        "before": sum(map(len, before.values())),
        "after": sum(map(len, actual.values())),
    }


def dashboard(admin, request):
    return protected_dashboard(request, admin)


@csrf_protect
def protected_dashboard(request, admin):
    if not permitted(admin, request):
        raise PermissionDenied

    profile = ps.request_profile(request)

    if not profile:
        return HttpResponseBadRequest(
            "Profil risiko belum dipilih."
        )

    initial_rows = target.scope_rows(request.user, profile)

    allowed_bpos = {
        r.proposer for r in initial_rows
        if not take.excluded(r)
    }

    requested_bpo = request.GET.get("proposer", "")
    requested_sort = request.GET.get("sort", "code")

    if requested_bpo and requested_bpo not in allowed_bpos:
        return HttpResponseBadRequest("BPO tidak valid.")

    if requested_sort not in ("code", "bpo", "unit"):
        return HttpResponseBadRequest("Sorting tidak valid.")

    simulation = None
    result = None
    error = ""

    if request.method == "POST":
        try:
            action = request.POST.get("action")

            if action == "simulate":
                selected = request.POST.getlist("selected")

                if len(selected) > MAX_ITEMS:
                    raise ValidationError(
                        "Maksimal 50 KRI per batch."
                    )

                entries = [
                    {
                        "id": pk,
                        "unit": request.POST.get(
                            f"unit_{pk}", ""
                        ),
                        "reference": request.POST.get(
                            f"reference_{pk}", ""
                        ),
                    }
                    for pk in selected
                ]

                simulation = preview(
                    admin, request, profile, entries
                )

            elif action == "commit":
                result = commit(
                    admin,
                    request,
                    profile,
                    request.POST.get("approval_token", ""),
                    request.POST.get("reason", ""),
                    request.POST.get("confirm") == "yes",
                )

            else:
                return HttpResponseBadRequest(
                    "Aksi tidak dikenal."
                )

        except ValidationError as exc:
            error = "; ".join(exc.messages)

        except DatabaseError:
            error = (
                "Transaksi database gagal. "
                "Batch tidak dapat diselesaikan."
            )

    rows = target.scope_rows(request.user, profile)

    active = [
        r for r in rows
        if not take.excluded(r)
    ]

    missing = [
        r for r in active
        if not current_unit(r)
    ]

    items = []
    locked_count = 0

    for row in missing:
        locked = ""

        try:
            guard(row)
        except ValidationError as exc:
            locked = "; ".join(exc.messages)
            locked_count += 1

        suggestion = recommendation(row)

        items.append({
            "row": row,
            "locked": locked,
            "suggestion": suggestion,
        })

    bpos = sorted({r.proposer for r in active})

    selected_bpo = request.GET.get("proposer", "")
    sort = request.GET.get("sort", "code")

    if selected_bpo and selected_bpo not in bpos:
        return HttpResponseBadRequest("BPO tidak valid.")

    if sort not in ("code", "bpo", "unit"):
        return HttpResponseBadRequest("Sorting tidak valid.")

    visible = [
        i for i in items
        if not selected_bpo
        or i["row"].proposer == selected_bpo
    ]

    def sort_key(item):
        row = item["row"]

        if sort == "bpo":
            return (row.proposer, row.code)

        if sort == "unit":
            return (
                item["suggestion"]["value"].casefold(),
                row.code,
            )

        return (row.code,)

    visible.sort(key=sort_key)

    paginator = Paginator(visible, 30)
    page = paginator.get_page(request.GET.get("page", 1))

    base = kqr.route(admin, "kqr")

    nav = urlencode({
        "profile": profile.pk,
        "unit_apply": "1",
        "proposer": selected_bpo,
        "sort": sort,
    })

    context = kqr.ctx(
        admin,
        request,
        title="Batch Unit Review & Approval",
        profile=profile,
        total=len(active),
        available=len(active) - len(missing),
        missing_count=len(missing),
        eligible=len(missing) - locked_count,
        locked_count=locked_count,
        items=page.object_list,
        page=page,
        bpos=bpos,
        selected_bpo=selected_bpo,
        selected_sort=sort,
        page_url=base + "?" + nav,
        back_url=base + "?" + urlencode({
            "profile": profile.pk,
        }),
        simulation=simulation,
        result=result,
        error=error,
    )

    return render(
        request,
        kqr.BASE + "unit_apply.html",
        context,
    )
