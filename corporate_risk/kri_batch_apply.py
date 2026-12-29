import hashlib
import json
from collections import defaultdict
from urllib.parse import urlencode
from uuid import uuid4

from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.http import HttpResponseBadRequest, HttpResponseNotAllowed
from django.shortcuts import redirect
from django.utils import timezone

from . import kri_batch_review as batch
from . import kri_manual as manual
from . import kri_kqr_views as kqr
from . import kri_workflow as wf
from . import kri_workflow_views as wv
from . import kri_profile_scope as ps
from . import kri_takeout_state as take
from . import kri_recommendation_preview as preview


SALT = "prisma.kri.batch.approval.v1"
MAX_AGE = 900
MAX_ITEMS = 500


def fingerprint(items):
    values = [
        [
            item["key"],
            kqr.token(item["row"]),
            item["before"],
            item["after"],
        ]
        for item in sorted(items, key=lambda i: i["key"])
    ]

    raw = json.dumps(
        values, sort_keys=True,
        ensure_ascii=False, default=str
    )

    return hashlib.sha256(raw.encode()).hexdigest()


def issue_token(admin, request, profile, items, simulation):
    if not manual.permitted(admin, request):
        return ""

    if (
        not profile or not items
        or len(items) > MAX_ITEMS
        or simulation["reduction"] <= 0
        or simulation["new_blockers"]
    ):
        return ""

    return signing.dumps({
        "actor": str(request.user.pk),
        "profile": profile.pk,
        "keys": sorted(i["key"] for i in items),
        "fingerprint": fingerprint(items),
        "reduction": simulation["reduction"],
    }, salt=SALT, compress=True)


def collect(rows, keys):
    selected = set(keys)
    ids = {key.partition(":")[0] for key in selected}
    items = []

    for row in rows:
        if str(row.pk) not in ids:
            continue

        if row.status != "draft" or not wf.can_edit(row):
            raise ValidationError(
                f"KRI {row.code} sudah tidak dapat direvisi."
            )

        form = kqr.EditForm(row)

        for item in preview.recommendations(
            row, form, kqr.META
        ):
            name = item["field"]
            key = f"{row.pk}:{name}"

            if name in batch.FIELDS and key in selected:
                items.append({
                    **item,
                    "key": key,
                    "row": row
                })

    if {i["key"] for i in items} != selected:
        raise ValidationError(
            "Rekomendasi berubah. Lakukan simulasi ulang."
        )

    return items


def all_blockers(rows):
    return {
        r.pk: batch.blocker_keys(r, rows)
        if not take.excluded(r) else set()
        for r in rows
    }


@transaction.atomic
def commit(admin, request, raw_token, reason, confirmed):
    if not manual.permitted(admin, request):
        raise PermissionDenied

    if not confirmed:
        raise ValidationError("Konfirmasi perubahan wajib.")

    reason = str(reason or "").strip()

    if not reason or len(reason) > 1000:
        raise ValidationError(
            "Alasan perubahan wajib, maksimal 1.000 karakter."
        )

    try:
        payload = signing.loads(
            raw_token,
            salt=SALT,
            max_age=MAX_AGE
        )
    except signing.BadSignature:
        raise ValidationError(
            "Simulasi tidak valid atau kedaluwarsa. Ulangi simulasi."
        ) from None

    if payload["actor"] != str(request.user.pk):
        raise PermissionDenied

    keys = payload["keys"]

    if (
        not keys or len(keys) > MAX_ITEMS
        or len(keys) != len(set(keys))
    ):
        raise ValidationError("Pilihan batch tidak valid.")

    profile = ps.selected_profile(payload["profile"])

    if not profile:
        raise ValidationError("Profil tidak tersedia.")

    scoped = ps.filter_profile(
        wv.scope(request.user), profile.pk
    )

    kwargs = {
        "of": ("self",)
    } if connection.features.has_select_for_update_of else {}

    # Lock profile rows in deterministic PK order.
    rows = list(
        scoped.select_for_update(**kwargs)
        .select_related("risk__summary")
        .prefetch_related("agreement_items", "takeout_events")
        .order_by("pk")
    )

    items = collect(rows, keys)

    if fingerprint(items) != payload["fingerprint"]:
        raise ValidationError(
            "Data berubah setelah simulasi. Lakukan simulasi ulang."
        )

    before_blockers = all_blockers(rows)

    grouped = defaultdict(list)
    for item in items:
        grouped[item["row"].pk].append(item)

    batch_id = uuid4().hex

    for changes in grouped.values():
        row = changes[0]["row"]

        obj = batch.apply_preview(row, changes)
        before = kqr.snapshot(row)
        after = kqr.snapshot(obj)

        changed = [
            {
                "field": k,
                "before": before[k],
                "after": after[k]
            }
            for k in before if before[k] != after[k]
        ]

        allowed = {
            "yellow" if i["field"] == "yellow"
            else kqr.META[i["field"]]
            for i in changes
        }

        if {i["field"] for i in changed} != allowed:
            raise ValidationError(
                f"Perubahan tidak sesuai pilihan: {row.code}"
            )

        notes = obj.source_notes
        rev = int(notes.get("draft_revision", 0)) + 1
        history = list(notes.get("draft_history", []))

        history.append({
            "revision": rev,
            "actor": request.user.get_username(),
            "actor_id": request.user.pk,
            "at": timezone.now().isoformat(),
            "reason": reason,
            "changes": changed,
            "batch_id": batch_id,
            "source": "batch_recommendation",
        })

        notes["draft_revision"] = rev
        notes["draft_history"] = history

        # Existing incomplete import fields remain unchanged.
        # No other validation errors are bypassed.
        missing = [
            field for field in (
                "category", "frequency", "pic", "evidence"
            )
            if not getattr(row, field)
            and getattr(obj, field) == getattr(row, field)
        ]

        obj.full_clean(exclude=missing)

        fields = ["source_notes"]

        if "yellow" in allowed:
            fields.append("yellow")

        obj.save(update_fields=fields)

    fresh = list(
        ps.filter_profile(
            wv.scope(request.user), profile.pk
        ).select_related("risk__summary")
        .prefetch_related("agreement_items", "takeout_events")
        .order_by("pk")
    )

    after_blockers = all_blockers(fresh)

    if set(before_blockers) != set(after_blockers):
        raise ValidationError("Keanggotaan profil berubah.")

    for pk, previous in before_blockers.items():
        if after_blockers[pk] - previous:
            raise ValidationError(
                "Perubahan menghasilkan blocker baru. Batch dibatalkan."
            )

    before_total = sum(map(len, before_blockers.values()))
    after_total = sum(map(len, after_blockers.values()))

    reduction = before_total - after_total

    if reduction != payload["reduction"] or reduction <= 0:
        raise ValidationError(
            "Hasil aktual berbeda dari simulasi. Batch dibatalkan."
        )

    return {
        "profile": profile.pk,
        "batch_id": batch_id,
        "rows": len(grouped),
        "changes": len(items),
        "before": before_total,
        "after": after_total,
        "reduction": reduction,
    }


def apply(admin, request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    try:
        result = commit(
            admin,
            request,
            request.POST.get("approval_token", ""),
            request.POST.get("reason", ""),
            request.POST.get("confirm") == "yes"
        )
    except ValidationError as exc:
        return HttpResponseBadRequest(
            "; ".join(exc.messages),
            content_type="text/plain; charset=utf-8"
        )

    messages.success(
        request,
        f"Batch {result['batch_id']}: "
        f"{result['changes']} rekomendasi pada "
        f"{result['rows']} KRI tersimpan. "
        f"Blocker berkurang {result['reduction']}."
    )

    return redirect(
        kqr.route(admin, "batch_review")
        + "?" + urlencode({"profile": result["profile"]})
    )
