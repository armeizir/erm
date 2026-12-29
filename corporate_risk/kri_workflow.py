"""Explicit review transitions; no EWS, RAS, metric or BA signing mutation."""
from . import kri_takeout_state as take
import hashlib,json
from django.core.exceptions import PermissionDenied,ValidationError
from django.db import transaction
from . import kri_kqr_views as kqr
from .kri_agreement_signers import unit_groups
from .kri_workflow_models import KRIReviewWorkflow as WF,KRIReviewEvent as Event

SUBMIT="corporate_risk.submit_kri_review"
VERIFY="corporate_risk.verify_kri_review"

def staff(user):
    return bool(user.is_authenticated and user.is_active and user.is_staff)

def member(user,unit,perm):
    return bool(staff(user) and user.has_perm(perm) and user.groups.filter(pk__in=unit_groups(unit)).exists())

def bpo(user,row):
    return member(user,row.proposer,SUBMIT)

def mrk(user):
    return member(user,"BID MRK",VERIFY)

def subject(row):
    # KQR hashes source plus all editable values; bind contextual risk title/year as well.
    data=[kqr.token(row),row.risk.no_risiko,row.risk.peristiwa_risiko,row.risk.summary.tahun]
    marker=take.marker(row)
    if marker is not None:data.append(marker)
    raw=json.dumps(data,
                   ensure_ascii=False,default=str,sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()

def wf_for(row,lock=False):
    qs=WF.objects
    if lock:qs=qs.select_for_update()
    return qs.filter(kri_id=row.pk).first()

def can_edit(row):
    w=wf_for(row)
    return not take.excluded(row) and not row.agreement_items.exists() and (not w or w.state=="revision_required")

def status(row):
    if take.excluded(row):return take.label(row)
    w=wf_for(row)
    links=row.agreement_items.all()
    if links.exists():
        signed=links.filter(agreement__evidence__isnull=False).exists()
        return ("Bukti BA tercatat" if signed else "Pending BA") if w else ("BA historis — bukti tercatat" if signed else "BA historis — menunggu bukti")
    if w and w.state!="revision_required" and w.subject_hash!=subject(row):
        return "Data berubah — perlu dikembalikan"
    return w.get_state_display() if w else "Draft"


def ba_weight_error(row):
    """Require an official, current weight approval before new BA."""

    from decimal import Decimal, InvalidOperation

    group = take.group_rows(row)

    if not group:
        return "Kelompok pembobotan tidak ditemukan."

    if any(take.unresolved(r) for r in group):
        return "Selesaikan seluruh keputusan Take Out sebelum BA."

    retained = [r for r in group if not take.excluded(r)]

    approval, valid = take.approval(row, group)

    if approval is None:
        return "Bobot kelompok belum disetujui MRK."

    if not valid:
        return "Persetujuan bobot tidak lagi valid; review ulang."

    weights = approval.weights

    if not isinstance(weights, dict) or not retained:
        return "Data persetujuan bobot tidak valid."

    if set(weights) != {str(r.pk) for r in retained}:
        return "Cakupan bobot tidak sesuai indikator yang dipertahankan."

    try:
        values = [Decimal(str(v)) for v in weights.values()]

        if not all(
            v.is_finite() and 0 <= v <= 100
            for v in values
        ):
            return "Terdapat bobot resmi tidak valid."

        if sum(values) != Decimal("100"):
            return "Total bobot resmi kelompok harus tepat 100%."

    except (InvalidOperation, ValueError, TypeError):
        return "Format bobot resmi tidak valid."

    return ""


def ba_error(row,unit=None,method=None):
    if str(row.risk.summary.tahun)!="2027":return ""
    if row.agreement_items.exists():return "KRI sudah terikat BA."
    if take.blocked(row):return take.label(row)
    if take.weight_error(row):return take.weight_error(row)
    w=wf_for(row)
    if not w or w.state!="verified" or w.subject_hash!=subject(row):
        return "KRI harus diverifikasi MRK pada revisi yang sama sebelum BA."

    # Apply the strengthened gate to the current profile.
    # Previously issued agreements and archived profiles remain unchanged.
    from . import kri_profile_scope as ps
    latest = ps.selected_profile()

    if latest and row.risk.summary_id == latest.pk:
        weight_error = ba_weight_error(row)
        if weight_error:
            return weight_error

    n=row.source_notes or {}
    if unit is not None and str(unit).strip()!=str(n.get("target_unit") or "").strip():
        return "Satuan BA harus sama dengan Draft yang sudah diverifikasi."
    if method is not None and str(method).strip()!=str(n.get("measurement_method") or "").strip():
        return "Metode BA harus sama dengan Draft yang sudah diverifikasi."
    return ""

def actions(user,row,w):
    if take.excluded(row) or row.agreement_items.exists():return []
    state=w.state if w else "draft"
    result=[]
    if bpo(user,row):
        if state in ("draft","revision_required"):result.append(("submit","Ajukan ke MRK"))
        elif state=="submitted" and w.submitter_id==user.pk:result.append(("withdraw","Tarik pengajuan"))
    if mrk(user) and w and w.submitter_id!=user.pk:
        if state=="submitted":result.extend([("start","Mulai Review"),("return","Kembalikan untuk Revisi")])
        if state=="under_review":
            result.extend([("verify","Verifikasi KRI"),("return","Kembalikan untuk Revisi")])
        if state=="verified":result.append(("return","Buka Kembali untuk Revisi"))
    return result

def blocking(row):
    q=kqr.examine(row)
    return [c["label"] for c in q["checks"] if c["state"]=="block"] + ([take.weight_error(row)] if take.weight_error(row) else [])

@transaction.atomic
def transition(user,pk,action,reason,expected,confirmed=False):
    row=kqr.scoped().select_for_update().get(pk=pk)
    w=wf_for(row,lock=True)
    allowed=dict(actions(user,row,w))
    if action not in allowed:raise PermissionDenied
    reason=str(reason or "").strip()
    if not reason or len(reason)>1500:raise ValidationError("Alasan/catatan wajib diisi (maksimum 1500 karakter).")
    current=subject(row)
    # UI token includes workflow state and row snapshot. Recheck after row lock.
    if expected!=token(row,w):raise ValidationError("Data atau status berubah; muat ulang halaman.")
    old=w.state if w else "draft"
    if action in ("start","verify") and w.subject_hash!=current:
        raise ValidationError("Data berubah sejak pengajuan. Kembalikan untuk revisi.")
    if action in ("submit","verify"):
        blocks=blocking(row)
        if blocks:raise ValidationError("Lengkapi pemeriksaan wajib: "+", ".join(blocks))
    if action=="verify" and not confirmed:
        raise ValidationError("Checklist verifikasi MRK wajib dikonfirmasi.")
    new={"submit":"submitted","withdraw":"revision_required","start":"under_review","return":"revision_required","verify":"verified"}[action]
    if not w:
        w=WF.objects.create(kri=row,state=new,subject_hash=current,submitter=user)
    else:
        w.state=new
        if action=="submit":
            w.subject_hash=current;w.submitter=user;w.reviewer=None
        elif action in ("start","return","verify"):w.reviewer=user
        w.save()
    Event.objects.create(workflow=w,action=action,from_state=old,to_state=new,
                         subject_hash=current,actor=user,actor_name=user.get_username()[:150],reason=reason)
    return w

def token(row,w):
    raw=json.dumps([subject(row),w.state if w else None,w.updated_at.isoformat() if w else None,w.subject_hash if w else None]).encode()
    return hashlib.sha256(raw).hexdigest()
