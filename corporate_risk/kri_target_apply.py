"""Transactional target revisions with signed MRK confirmation."""

from copy import deepcopy
from urllib.parse import urlencode
from uuid import uuid4

from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, connection, transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect
from django.utils import timezone

from . import kri_manual as manual
from . import kri_kqr_views as kqr
from . import kri_workflow as wf
from . import kri_workflow_views as wv
from . import kri_profile_scope as ps
from . import kri_takeout_state as take
from . import kri_batch_review as batch
from . import kri_batch_apply as existing

from .kri_monitoring_models import KRIMonitorSetup
from .kri_target_batch import simulate_target
from .kri_quality import target_check
from .kri_inline_advice import threshold_check


SALT = "prisma.kri.target.apply.v28d1"
MAX_AGE = 900
MAX_ITEMS = 30


def permitted(admin, request):

    return bool(
        manual.permitted(admin, request)
        and wf.mrk(request.user)
    )


def guard(row):

    if (
        row.status != "draft"
        or take.blocked(row)
        or not wf.can_edit(row)
        or row.agreement_items.exists()
        or KRIMonitorSetup.objects.filter(
            kri_id=row.pk
        ).exists()
    ):

        raise ValidationError(
            f"{row.code}: KRI terkunci atau take out belum selesai."
        )


def scope_rows(user, profile, lock=False):

    queryset = ps.filter_profile(
        wv.scope(user), profile.pk
    )

    if lock:

        options = (
            {"of": ("self",)}
            if connection.features.has_select_for_update_of
            else {}
        )

        queryset = queryset.select_for_update(**options)

    rows = list(
        queryset
        .select_related("risk__summary")
        .prefetch_related(
            "agreement_items",
            "takeout_events"
        )
        .order_by("pk")[:2001]
    )

    if len(rows) > 2000:
        raise ValidationError("Cakupan profil terlalu besar.")

    return rows


def normalize(items):

    if not items or len(items) > MAX_ITEMS:

        raise ValidationError(
            "Pilih maksimal 30 KRI per persetujuan target."
        )

    result = []

    for item in items:

        try:
            pk = int(item["pk"])
        except (ValueError, TypeError, KeyError):
            raise ValidationError("ID KRI tidak valid.") from None

        if pk <= 0:
            raise ValidationError("ID KRI tidak valid.")

        result.append({
            "pk": pk,
            "target": str(item.get("target") or "").strip(),
            "reference": str(item.get("reference") or "").strip(),
        })

    if len({i["pk"] for i in result}) != len(result):
        raise ValidationError("KRI terpilih tidak boleh ganda.")

    return sorted(result, key=lambda i: i["pk"])


def fingerprint(row):

    return take.digest([
        kqr.token(row),
        wf.status(row),
        take.marker(row),
    ])


def prepare(rows, items):

    indexed = {r.pk: r for r in rows}

    plans = []

    for item in normalize(items):

        row = indexed.get(item["pk"])

        if row is None:
            raise ValidationError("KRI di luar cakupan profil.")

        guard(row)

        if threshold_check(row)[0] == "block":

            raise ValidationError(
                f"{row.code}: selesaikan blocker threshold."
            )

        try:

            simulation = simulate_target(
                row,
                item["target"],
                item["reference"],
            )

        except ValueError as exc:

            raise ValidationError(
                f"{row.code}: {exc}"
            ) from None

        if simulation["after"]["reason"] != "inside":

            raise ValidationError(
                f"{row.code}: target belum terbukti "
                "selaras dengan ambang hijau."
            )

        candidate = deepcopy(row)

        notes = deepcopy(row.source_notes or {})

        notes["target"] = item["target"]
        notes["target_reference"] = item["reference"]

        candidate.source_notes = notes

        from .kri_threshold_apply import (
            DOMAIN_KEY,
            validate_target_domain,
        )

        if DOMAIN_KEY in notes:

            validate_target_domain(
                candidate, notes[DOMAIN_KEY]
            )

        changes = []

        for field in ("target", "target_reference"):

            before = (row.source_notes or {}).get(field)
            after = notes.get(field)

            if before != after:

                changes.append({
                    "field": field,
                    "before": before,
                    "after": after,
                })

        if not changes:

            raise ValidationError(
                f"{row.code}: tidak ada perubahan target."
            )

        plans.append({
            "row": row,
            "candidate": candidate,
            "changes": changes,
            "item": item,
            "fingerprint": fingerprint(row),
        })

    candidates = {
        p["row"].pk: p["candidate"]
        for p in plans
    }

    proposed_rows = [
        candidates.get(r.pk, r)
        for r in rows
    ]

    for p in plans:

        before = batch.blocker_keys(
            p["row"], rows
        )

        after = batch.blocker_keys(
            p["candidate"], proposed_rows
        )

        if after - before:

            raise ValidationError(
                f"{p['row'].code}: muncul blocker baru."
            )

    return plans


def issue_token(admin, request, profile, items, expected=None):

    if not permitted(admin, request):
        raise PermissionDenied

    plans = prepare(
        scope_rows(request.user, profile),
        items,
    )

    if expected is not None:

        actual = {
            str(p["row"].pk): p["fingerprint"]
            for p in plans
        }

        if actual != expected:

            raise ValidationError(
                "Data berubah saat preview. Ulangi simulasi."
            )

    return signing.dumps(
        {
            "actor": str(request.user.pk),
            "profile": profile.pk,
            "items": [p["item"] for p in plans],
            "fingerprints": [
                p["fingerprint"] for p in plans
            ],
        },
        salt=SALT,
        compress=True,
    )


def persist(plan, user, reason, batch_id):

    row = plan["row"]

    obj = plan["candidate"]

    notes = obj.source_notes

    history = list(
        notes.get("draft_history", [])
    )

    revision = int(
        notes.get("draft_revision", 0)
    ) + 1

    history.append({
        "revision": revision,
        "actor": user.get_username(),
        "actor_id": user.pk,
        "at": timezone.now().isoformat(),
        "reason": reason,
        "changes": plan["changes"],
        "batch_id": batch_id,
        "source": "batch_target_apply",
    })

    notes["draft_revision"] = revision
    notes["draft_history"] = history

    # Preserve unchanged incomplete legacy import fields.
    missing = [
        field
        for field in (
            "category", "frequency", "pic", "evidence"
        )
        if not getattr(row, field)
        and getattr(obj, field) == getattr(row, field)
    ]

    obj.full_clean(exclude=missing)

    # Only target metadata and revision history may change.
    obj.save(update_fields=["source_notes"])


@transaction.atomic
def commit(
    admin, request, profile, raw_token, reason, confirmed
):

    if not permitted(admin, request):
        raise PermissionDenied

    if not confirmed:
        raise ValidationError("Konfirmasi MRK wajib.")

    reason = str(reason or "").strip()

    if not reason or len(reason) > 1000:

        raise ValidationError(
            "Alasan wajib, maksimal 1000 karakter."
        )

    try:

        payload = signing.loads(
            raw_token,
            salt=SALT,
            max_age=MAX_AGE,
        )

    except signing.BadSignature:

        raise ValidationError(
            "Preview tidak valid atau kedaluwarsa."
        ) from None

    if (
        payload["actor"] != str(request.user.pk)
        or payload["profile"] != profile.pk
    ):
        raise PermissionDenied

    rows = scope_rows(
        request.user, profile, lock=True
    )

    plans = prepare(rows, payload["items"])

    if [
        p["fingerprint"] for p in plans
    ] != payload["fingerprints"]:

        raise ValidationError(
            "Data berubah. Lakukan preview ulang."
        )

    before = existing.all_blockers(rows)

    batch_id = uuid4().hex

    for plan in plans:
        persist(
            plan, request.user, reason, batch_id
        )

    fresh = scope_rows(request.user, profile)

    after = existing.all_blockers(fresh)

    if set(before) != set(after):

        raise ValidationError(
            "Keanggotaan profil berubah."
        )

    for pk in before:

        if after[pk] - before[pk]:

            raise ValidationError(
                "Blocker baru terdeteksi. Batch dibatalkan."
            )

    indexed = {r.pk: r for r in fresh}

    for plan in plans:

        saved = indexed[plan["row"].pk]

        if target_check(saved)["reason"] != "inside":

            raise ValidationError(
                "Hasil aktual tidak sesuai preview."
            )

        if (
            saved.source_notes.get("target")
            != plan["item"]["target"]
            or saved.source_notes.get("target_reference")
            != plan["item"]["reference"]
        ):

            raise ValidationError(
                "Integritas penyimpanan target gagal."
            )

    return {
        "batch_id": batch_id,
        "count": len(plans),
    }


def apply(admin, request, profile):

    try:

        result = commit(
            admin,
            request,
            profile,
            request.POST.get("approval_token", ""),
            request.POST.get("reason"),
            request.POST.get("confirm") == "yes",
        )

    except ValidationError as exc:

        return HttpResponseBadRequest(
            "; ".join(exc.messages),
            content_type="text/plain; charset=utf-8",
        )

    except DatabaseError:

        return HttpResponseBadRequest(
            "Database sibuk. Transaksi dibatalkan."
        )

    messages.success(
        request,
        f"{result['count']} target KRI tersimpan. "
        f"Batch: {result['batch_id']}"
    )

    return redirect(
        kqr.route(admin, "kqr")
        + "?"
        + urlencode({
            "profile": profile.pk,
            "target_batch": "1",
        })
    )
