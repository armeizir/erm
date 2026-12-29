"""Transactional governance, independent from completeness checks."""
import re
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from . import kri_takeout_state as st, kri_workflow as wf, kri_kqr_views as kqr
from .kri_takeout_math import distribute
from .kri_takeout_models import KRITakeOutEvent, KRIWeightApproval
from .kri_monitoring_models import KRIMonitorSetup

def reason_text(reason):
    reason=str(reason or "").strip()
    if not reason or len(reason)>1500:raise ValidationError("Catatan wajib diisi, maksimum 1500 karakter.")
    return reason

def token(rows):
    latest,_=st.approval(rows[0],rows)
    return st.digest([st.membership(rows),[kqr.token(r) for r in rows],[(r.pk,wf.status(r)) for r in rows],getattr(latest,'pk',None)])

def actions(user,row):
    state=st.state(row)
    if state=="pending" and wf.mrk(user):return [("approved","Setujui Take Out"),("rejected","Tolak Take Out"),("clarification","Minta Klarifikasi BPO")]
    if state=="clarification" and wf.bpo(user,row):return [("resubmitted","Kirim Klarifikasi ke MRK")]
    return []

def snapshot(row):
    return dict(code=row.code,indicator=row.indicator,category=row.category,green=row.green,yellow=row.yellow,red=row.red,
                frequency=row.frequency,pic=row.pic,source_notes=row.source_notes,review_notes=row.review_notes,source_sha256=row.source_sha256)

def locked(pk):
    anchor=kqr.scoped().get(pk=pk)
    rows=st.group_rows(anchor,lock=True)
    return next(r for r in rows if r.pk==pk),rows

def guard(rows):
    if any(r.agreement_items.exists() for r in rows) or KRIMonitorSetup.objects.filter(kri_id__in=[r.pk for r in rows]).exists():
        raise ValidationError("Kelompok telah terkait BA/monitoring. Gunakan perubahan formal terpisah; data historis tidak boleh ditimpa.")
    if any(not wf.can_edit(r) for r in rows if not st.excluded(r)):
        raise ValidationError("Kembalikan workflow anggota kelompok ke tahap draft/revisi sebelum keputusan atau pembobotan.")


def replacement_ids(event):
    if event is None:
        return set()

    ids = {event.replacement_id} if event.replacement_id else set()

    for item in (event.snapshot or {}).get("replacements", []):
        if isinstance(item, dict):
            raw = str(item.get("id", ""))
            if re.fullmatch("[0-9]+", raw):
                ids.add(int(raw))

    return ids


def minimum_replacements(row, latest=None):
    note = (
        str((row.source_notes or {}).get("notes", ""))
        + " " + str(row.review_notes or "")
    ).lower()

    if (
        any(w in note for w in ("diganti", "pengganti"))
        and re.search(
            r"(?:nomor|no[.]?)[ ]*[0-9]+[ ]*(?:dan|&)[ ]*[0-9]+",
            note
        )
    ):
        return 2

    if any(w in note for w in (
        "terakomod", "duplik", "indikator no",
        "pengganti", "diganti"
    )) or replacement_ids(latest):
        return 1

    return 0


def normalize_replacements(value):
    values = value if isinstance(value, (list, tuple)) else [value]
    ids = []

    for raw in values:
        raw = str(raw or "").strip()
        if not raw:
            continue
        if not re.fullmatch("[0-9]+", raw) or int(raw) <= 0:
            raise ValidationError("ID pengganti tidak valid.")

        pk = int(raw)
        if pk in ids:
            raise ValidationError("Pengganti tidak boleh duplikat.")
        ids.append(pk)

    return ids


@transaction.atomic
def decide(user, pk, action, reason, replacement_id, expected):
    row, rows = locked(pk)

    if action not in dict(actions(user, row)):
        raise PermissionDenied

    if expected != token(rows):
        raise ValidationError("Data berubah. Muat ulang halaman.")

    guard(rows)
    reason = reason_text(reason)
    ids = normalize_replacements(replacement_id)

    candidates = {
        r.pk: r for r in rows
        if r.pk != row.pk and not st.blocked(r)
    }

    if not set(ids).issubset(candidates):
        raise ValidationError(
            "Pengganti harus dipertahankan pada kelompok yang sama."
        )

    replacements = [candidates[i] for i in ids]
    latest = st.event(row)

    if action in ("approved", "rejected", "clarification"):
        if latest and latest.actor_id == user.pk and latest.action == "resubmitted":
            raise PermissionDenied

    if action == "approved":
        if not any(
            r.pk != row.pk and not st.excluded(r)
            for r in rows
        ):
            raise ValidationError("Tidak boleh mengeluarkan indikator terakhir.")

        for other in rows:
            if other.pk != row.pk and st.excluded(other):
                if row.pk in replacement_ids(st.event(other)):
                    raise ValidationError(
                        "Indikator masih menjadi pengganti untuk " + other.code
                    )

        required = minimum_replacements(row, latest)

        if len(replacements) < required:
            raise ValidationError(
                f"Usulan ini memerlukan minimal {required} indikator pengganti."
            )

    replacement = replacements[0] if replacements else None

    return KRITakeOutEvent.objects.create(
        kri=row, replacement=replacement,
        action=action, actor=user,
        actor_name=user.get_username()[:150],
        reason=reason,
        snapshot={
            "indicator": snapshot(row),
            "replacement": snapshot(replacement) if replacement else None,
            "replacements": [
                {"id": r.pk, **snapshot(r)}
                for r in replacements
            ],
            "replacement_schema": 2,
        }
    )


@transaction.atomic
def approve_weights(user,pk,mode,manual,reason,expected,confirmed,preview=None):
    if not wf.mrk(user):raise PermissionDenied
    row,rows=locked(pk)
    if expected!=token(rows):raise ValidationError("Data berubah. Muat ulang halaman.")
    guard(rows)
    if not confirmed:raise ValidationError("Konfirmasi MRK wajib.")
    if any(st.unresolved(r) for r in rows):raise ValidationError("Selesaikan semua usulan take out dalam kelompok.")
    retained=[r for r in rows if not st.excluded(r)]
    try:weights=distribute(retained,mode,manual)
    except ValueError as e:raise ValidationError(str(e))
    if preview!=st.digest([expected,mode,weights]):raise ValidationError("Simulasikan bobot dan periksa hasil sebelum persetujuan.")
    return KRIWeightApproval.objects.create(group_key=st.group_key(row),anchor=row,actor=user,actor_name=user.get_username()[:150],
        mode=mode,reason=reason_text(reason),signature=st.digest(st.membership(rows)),snapshot=st.membership(rows),weights=weights)
