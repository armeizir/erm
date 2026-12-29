"""Actual monitoring only after verified KRI and matching BA evidence. Never sends alerts."""
from . import kri_takeout_state as take
import hashlib,json
from datetime import timedelta
from django.core.exceptions import PermissionDenied,ValidationError
from django.db import transaction
from django.utils import timezone
from . import kri_workflow as wf,kri_kqr_views as kqr
from .kri_monitoring_core import frequency,period,validate_threshold,value_status,due_summary
from .kri_monitoring_models import KRIMonitorSetup as Setup,KRIRealization as Real
from .kri_agreement_models import KRIAgreementEvidence


def ba_monitor_weight_error(row, item):
    """Validate approval provenance before activating current KRI."""
    from decimal import Decimal, InvalidOperation
    from . import kri_profile_scope as ps

    latest = ps.selected_profile()

    current = bool(
        latest and row.risk.summary_id == latest.pk
    )
    traceable = "weight_approval_signature" in item

    # Preserve compatibility with historical BA.
    if not current and not traceable:
        return ""

    error = wf.ba_weight_error(row)
    if error:
        return error

    approval, valid = take.approval(row)

    if not approval or not valid:
        return "Persetujuan bobot MRK tidak valid."

    if (
        item.get("weight_approval_id") != approval.pk
        or item.get("weight_approval_signature") != approval.signature
    ):
        return "Versi persetujuan bobot dalam BA tidak sesuai."

    try:
        archived = Decimal(str(item.get("weight_pct")))
        approved = Decimal(str(approval.weights.get(str(row.pk))))

        if (
            not archived.is_finite()
            or not approved.is_finite()
            or archived != approved
        ):
            return "Bobot BA berbeda dari bobot persetujuan MRK."

    except (InvalidOperation, TypeError, ValueError, AttributeError):
        return "Bobot BA tidak valid."

    return ""


def gate(row):
    if take.blocked(row):return None,None,take.label(row)
    w=wf.wf_for(row)
    if not w or w.state!="verified" or w.subject_hash!=wf.subject(row):return None,None,"KRI belum diverifikasi MRK pada revisi ini."
    if wf.blocking(row):return None,None,"Pemeriksaan wajib KRI belum lengkap."
    links=list(row.agreement_items.select_related("agreement")[:2])
    if len(links)!=1:return None,None,"Memerlukan tepat satu BA yang terhubung."
    a=links[0].agreement
    ev=KRIAgreementEvidence.objects.filter(agreement_id=a.pk).defer("pdf").first()
    if not ev:return None,None,"Bukti BA belum tercatat."
    n=row.source_notes or {};s=a.snapshot or {}
    raw=json.dumps(s,ensure_ascii=False,sort_keys=True,separators=(",",":"),default=str).encode()
    if hashlib.sha256(raw).hexdigest()!=a.snapshot_sha256:return None,None,"Integritas snapshot BA tidak cocok."
    data=[x for x in s.get("rows",[]) if isinstance(x,dict) and x.get("kri_id")==row.pk]
    expected={"code":row.code,"indicator":row.indicator,"unit":str(n.get("target_unit") or "").strip(),"method":str(n.get("measurement_method") or "").strip(),
        "green":row.green,"yellow":row.yellow,"red":row.red,"frequency":row.frequency}
    if len(data)!=1 or a.risk_id!=row.risk_id or a.proposer!=row.proposer or any(data[0].get(k)!=v for k,v in expected.items()):
        return None,None,"Snapshot BA tidak cocok dengan KRI terkini."
    weight_error = ba_monitor_weight_error(row, data[0])
    if weight_error:
        return None, None, weight_error
    if not frequency(row.frequency):return None,None,"Frekuensi berbasis kejadian/khusus belum didukung."
    return a,ev,""


def validate_realization_integrity(setup, real, today=None):
    """Revalidate submitted values and evidence before MRK verification."""

    try:
        start, end = period(
            real.period_start, setup.config["frequency"]
        )

        if (
            start != real.period_start
            or end != real.period_end
            or start < setup.start_date
            or end >= (today or timezone.localdate())
            or real.deadline != end + timedelta(days=setup.grace_days)
        ):
            raise ValidationError("Periode atau deadline realisasi tidak valid.")

        _, status = value_status(setup.config, real.value)

    except (ValueError, KeyError, TypeError) as exc:
        raise ValidationError(str(exc))

    if status != real.status:
        raise ValidationError(
            "Status realisasi berbeda dari hasil perhitungan threshold BA."
        )

    ref = str(real.evidence_ref or "").strip()
    note = str(real.note or "").strip()

    if not ref or len(ref) > 500:
        raise ValidationError("Referensi bukti wajib dan harus valid.")

    if len(note) > 1500:
        raise ValidationError("Catatan maksimal 1500 karakter.")

    if status == "Bahaya" and not note:
        raise ValidationError("Catatan tindakan untuk status Bahaya wajib.")

    validate_realization_pdf(
        bytes(real.evidence_pdf or b""),
        real.evidence_hash,
    )


def validate_realization_pdf(data, expected_hash=None):
    if expected_hash is not None:
        actual_hash = hashlib.sha256(data).hexdigest() if data else ""

        if actual_hash != expected_hash:
            raise ValidationError("Checksum bukti realisasi tidak cocok.")

    if not data:
        return

    if len(data) > 2 * 1024 * 1024:
        raise ValidationError("PDF maksimal 2 MB.")

    if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-2048:]:
        raise ValidationError("Format PDF tidak valid.")

    from io import BytesIO
    from pypdf import PdfReader

    try:
        reader = PdfReader(BytesIO(data))

        if reader.is_encrypted or len(reader.pages) < 1:
            raise ValueError("PDF kosong atau terenkripsi.")

    except Exception as exc:
        raise ValidationError(
            "Bukti PDF tidak dapat dibaca."
        ) from exc


def current(row,setup):
    a,ev,error=gate(row)
    if error:return error
    if setup.agreement_id!=a.pk or setup.evidence_hash!=ev.sha256 or setup.subject_hash!=wf.subject(row):
        return "Konfigurasi monitoring tidak lagi sesuai revisi atau bukti BA. Hentikan input; minta review MRK."

    expected = {
        "rules": [row.green, row.yellow, row.red],
        "unit": str((row.source_notes or {}).get("target_unit") or ""),
        "frequency": frequency(row.frequency),
    }

    if not isinstance(setup.config, dict) or any(
        setup.config.get(key) != value
        for key, value in expected.items()
    ):
        return "Konfigurasi monitoring tidak sesuai threshold atau metadata BA."

    return ""

def locked_row(pk):return kqr.scoped().select_for_update().get(pk=pk)

@transaction.atomic
def activate(user,pk,data):
    if not wf.mrk(user):raise PermissionDenied
    row=locked_row(pk)
    if Setup.objects.filter(kri=row).exists():raise ValidationError("Konfigurasi telah ada; perubahan tidak otomatis diizinkan.")
    a,ev,error=gate(row)
    if error:raise ValidationError(error)
    if hashlib.sha256(bytes(ev.pdf)).hexdigest()!=ev.sha256:raise ValidationError("Integritas bukti BA tidak cocok.")
    if data["token"]!=wf.subject(row):raise ValidationError("KRI berubah; muat ulang.")
    if data.get("confirm") is not True:raise ValidationError("Konfirmasi MRK wajib.")
    kind=frequency(row.frequency)
    config=dict(rules=[row.green,row.yellow,row.red],unit=str((row.source_notes or {}).get("target_unit") or ""),mode=data["mode"],low=data["low"],high=data["high"],frequency=kind)
    try:
        validate_threshold(config["rules"],config["unit"],config["low"],config["high"],config["mode"])
        if period(data["start_date"],kind)[0]!=data["start_date"]:raise ValueError("Tanggal awal harus awal periode sesuai frekuensi.")
    except ValueError as e:raise ValidationError(str(e))
    if not 1<=data["grace_days"]<=60:raise ValidationError("Toleransi hari 1–60.")
    return Setup.objects.create(kri=row,agreement=a,subject_hash=wf.subject(row),evidence_hash=ev.sha256,config=config,start_date=data["start_date"],grace_days=data["grace_days"],created_by=user)

@transaction.atomic
def submit(user,pk,data,pdf=b""):
    row=locked_row(pk)
    if not wf.bpo(user,row):raise PermissionDenied
    setup=Setup.objects.select_for_update().filter(kri=row).first()
    if not setup:raise ValidationError("Monitoring belum dikonfigurasi.")
    err=current(row,setup)
    if err:raise ValidationError(err)
    if data["token"]!=setup.subject_hash:raise ValidationError("Konfigurasi berubah.")
    try:
        start,end=period(data["day"],setup.config["frequency"])
        if start<setup.start_date or end>=timezone.localdate():raise ValueError("Periode belum berakhir atau di luar awal monitoring.")
        value,status=value_status(setup.config,data["value"])
    except ValueError as exc:raise ValidationError(str(exc))
    latest=Real.objects.filter(setup=setup,period_start=start).order_by("-attempt").first()
    if latest and latest.state!="returned":raise ValidationError("Realisasi periode ini telah diajukan atau diverifikasi.")
    expected=latest.pk if latest else 0
    if data["previous"]!=expected:raise ValidationError("Realisasi berubah, muat ulang halaman.")
    ref=data["evidence_ref"].strip();note=data.get("note","").strip()
    if not ref or len(ref)>500:raise ValidationError("Referensi bukti wajib.")
    if status=="Bahaya" and not note:raise ValidationError("Catatan tindakan/penyebab wajib untuk Bahaya.")
    if len(note)>1500:raise ValidationError("Catatan maksimal 1500 karakter.")
    validate_realization_pdf(pdf)
    return Real.objects.create(setup=setup,period_start=start,period_end=end,deadline=end+timedelta(days=setup.grace_days),attempt=(latest.attempt+1 if latest else 1),
        value=value,status=status,state="submitted",evidence_ref=ref,evidence_pdf=pdf,evidence_hash=hashlib.sha256(pdf).hexdigest() if pdf else "",note=note,submitted_by=user)

@transaction.atomic
def review(user,pk,real_id,action,note,confirmed):
    if not wf.mrk(user):raise PermissionDenied
    row=locked_row(pk);setup=Setup.objects.select_for_update().get(kri=row)
    err=current(row,setup)
    if err:raise ValidationError(err)
    real=Real.objects.select_for_update().get(pk=real_id,setup=setup)
    if real.state!="submitted" or real.submitted_by_id==user.pk:raise PermissionDenied
    if action not in ("verify","return") or not note.strip() or len(note)>1500:raise ValidationError("Catatan keputusan wajib.")
    if action=="verify" and not confirmed:raise ValidationError("Konfirmasi bukti dan nilai realisasi wajib.")
    if action == "verify":
        validate_realization_integrity(setup, real)

    real.state="verified" if action=="verify" else "returned"
    real.reviewed_by=user;real.reviewed_at=timezone.now();real.review_note=note.strip()
    real.save(update_fields=["state","reviewed_by","reviewed_at","review_note"])
    return real

def latest_attempts(setup):
    rows=Real.objects.filter(setup=setup).defer("evidence_pdf").select_related("submitted_by","reviewed_by").order_by("-period_start","-attempt")
    latest={}
    for r in rows:latest.setdefault(r.period_start,r)
    return latest
