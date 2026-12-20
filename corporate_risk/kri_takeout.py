"""Transactional governance, independent from completeness checks."""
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

@transaction.atomic
def decide(user,pk,action,reason,replacement_id,expected):
    row,rows=locked(pk)
    if action not in dict(actions(user,row)):raise PermissionDenied
    if expected!=token(rows):raise ValidationError("Data berubah. Muat ulang halaman.")
    guard(rows)
    reason=reason_text(reason)
    replacement=next((r for r in rows if str(r.pk)==str(replacement_id) and r.pk!=row.pk and not st.blocked(r)),None)
    if replacement_id and not replacement:raise ValidationError("Pengganti harus indikator yang dipertahankan pada kelompok yang sama.")
    if action in ('approved','rejected','clarification'):
        prev=st.event(row)
        if prev and prev.actor_id==user.pk and prev.action=='resubmitted':raise PermissionDenied
    if action=="approved":
        if not any(r.pk!=row.pk and not st.excluded(r) for r in rows):raise ValidationError("Tidak boleh mengeluarkan indikator terakhir.")
        note=(str((row.source_notes or {}).get("notes",""))+" "+str(row.review_notes or "")).lower()
        latest=st.event(row)
        if (any(word in note for word in ("terakomod","duplik","indikator no","pengganti")) or (latest and latest.replacement_id)) and not replacement:
            raise ValidationError("Pilih indikator pengganti untuk usulan duplikasi/terakomodir.")
    return KRITakeOutEvent.objects.create(kri=row,replacement=replacement,action=action,actor=user,actor_name=user.get_username()[:150],
        reason=reason,snapshot={"indicator":snapshot(row),"replacement":snapshot(replacement) if replacement else None})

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
