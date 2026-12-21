"""Explicit roles, scoped references, immutable review; no historical writeback."""
import hashlib,json
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from .models import PenugasanUnitBisnis, ReAssessmentItem, ProfilRisikoKorporatPenyebab
from .pi_control_models import PIControlAssessment, PIControlReview
from .pi_control_core import METHOD,calculate

def staff(u):
    return u.is_authenticated and u.is_active and u.is_staff

def roles(u,role):
    if not staff(u):return []
    return list(PenugasanUnitBisnis.objects.filter(user=u,peran=role,aktif=True).values_list("unit_bisnis_id",flat=True))

def mrk(u):
    return bool(staff(u) and u.has_perm("risk.review_picontrolassessment") and u.groups.filter(name__iexact="BID MRK").exists())

def author_units(u):
    return roles(u,"RISK_OFFICER") if staff(u) and u.has_perm("risk.add_picontrolassessment") else []

def reviewer_units(u):
    return roles(u,"PAIRING_OFFICER") if staff(u) and u.has_perm("risk.review_picontrolassessment") else []

def scope(u,qs):
    if not staff(u) or not u.has_perm("risk.view_picontrolassessment"):return qs.none()
    if u.is_superuser or mrk(u):return qs
    return qs.filter(unit_id__in=set(author_units(u)+reviewer_units(u)+roles(u,"RISK_CHAMPION")))

def subject(unit_risk_id,corporate_cause_id,lock=False):
    if bool(unit_risk_id)==bool(corporate_cause_id):raise ValidationError("Pilih tepat satu objek risiko.")
    if unit_risk_id:
        qs=ReAssessmentItem.objects
        if lock:qs=qs.select_for_update()
        obj=qs.get(pk=unit_risk_id)
        if obj.unit_bisnis_id!=obj.summary.unit_bisnis_id or not obj.is_active:raise ValidationError("Risiko unit tidak aktif atau unit tidak konsisten.")
        unit=obj.unit_bisnis_id
        profile=obj.summary
        ref={"type":"unit","id":obj.pk,"profile":profile.pk,"year":profile.tahun,"label":str(obj),"event":obj.peristiwa_risiko,"cause":obj.penyebab_risiko,"description":obj.deskripsi_peristiwa_risiko}
    else:
        qs=ProfilRisikoKorporatPenyebab.objects
        if lock:qs=qs.select_for_update()
        obj=qs.get(pk=corporate_cause_id)
        unit=obj.pemilik_risiko_id
        profile=obj.risiko_korporat.summary
        ref={"type":"corp","id":obj.pk,"risk":obj.risiko_korporat_id,"profile":profile.pk,
             "year":profile.tahun,"label":str(obj),"cause":obj.penyebab_risiko,"event":obj.risiko_korporat.peristiwa_risiko}
    control=(obj.existing_control or "").strip()
    if not unit or not control:raise ValidationError("Pemilik risiko dan deskripsi existing control wajib tersedia pada profil.")
    snapshot=json.dumps(dict(ref,unit=unit,control=control,kind=obj.jenis_existing_control_id),ensure_ascii=False,sort_keys=True)
    return unit,snapshot,hashlib.sha256(snapshot.encode()).hexdigest()

def fill(u,obj):
    unit,snapshot,digest=subject(obj.unit_risk_id,obj.corporate_cause_id,lock=True)
    if unit not in author_units(u):raise PermissionDenied
    if not obj.evidence.strip() or not obj.note.strip():raise ValidationError("Referensi bukti dan dasar penilaian wajib diisi.")
    try:_,score,rating,factor=calculate(obj.q1,obj.q2,obj.q3)
    except ValueError as e:raise ValidationError(str(e)) from None
    obj.unit_id=unit;obj.control_snapshot=snapshot;obj.subject_hash=digest
    obj.method_version=METHOD;obj.score=score;obj.rating=rating;obj.factor=factor;obj.submitted_by=u

def can_review(u,obj):
    return bool(staff(u) and u.has_perm("risk.view_picontrolassessment") and u.pk!=obj.submitted_by_id and (mrk(u) or obj.unit_id in reviewer_units(u)))

@transaction.atomic
def review(u,pk,decision,note):
    obj=PIControlAssessment.objects.select_for_update().get(pk=pk)
    if not can_review(u,obj):raise PermissionDenied
    if PIControlReview.objects.filter(assessment=obj).exists():raise ValidationError("Penilaian sudah direview; buat penilaian baru jika diperlukan.")
    if decision not in ("verified","returned") or not str(note or "").strip() or len(note)>3000:raise ValidationError("Keputusan dan catatan review wajib valid (maksimum 3000 karakter).")
    if decision=="verified":
        unit,_,digest=subject(obj.unit_risk_id,obj.corporate_cause_id,lock=True)
        if (unit,digest)!=(obj.unit_id,obj.subject_hash):raise ValidationError("Objek kontrol berubah; kembalikan dan minta penilaian baru.")
        _,score,rating,factor=calculate(obj.q1,obj.q2,obj.q3)
        if (score,rating,factor,obj.method_version)!=(obj.score,obj.rating,obj.factor,METHOD):raise ValidationError("Skor atau versi metode berbeda; tidak dapat diverifikasi.")
    return PIControlReview.objects.create(assessment=obj,decision=decision,note=note.strip(),reviewed_by=u)
