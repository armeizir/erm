"""Bridge existing EWS engine to verified KRI realization. No email sent here."""
from datetime import timedelta
from uuid import uuid4
from django.contrib.admin.models import LogEntry,ADDITION,CHANGE
from django.contrib.contenttypes.models import ContentType
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied,ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from . import kri_monitoring as mon,kri_workflow as wf
from .kri_agreement_signers import unit_groups
from .kri_monitoring_models import KRIMonitorSetup as Setup,KRIRealization as Real
from .kri_monitoring_core import frequency
from .kri_ews_core import markers,mapped_level,latest_closed
from risk.ews_models import EWSRule

SOURCE="kri_realization"

def allowed(user):
    return wf.mrk(user) and user.has_perm("risk.add_ewsrule") and user.has_perm("risk.change_ewsrule")

def valid_config(setup):
    row=setup.kri
    err=mon.current(row,setup)
    if err:raise ValidationError(err)
    c=setup.config
    if c["rules"]!=[row.green,row.yellow,row.red] or c["unit"]!=str((row.source_notes or {}).get("target_unit") or "") or c["frequency"]!=frequency(row.frequency):
        raise ValidationError("Konfigurasi monitoring berbeda dari KRI/BA.")
    try:return markers(c)
    except ValueError as exc:raise ValidationError(str(exc)) from exc

def recipients(row):
    return get_user_model().objects.filter(is_active=True,is_staff=True,groups__pk__in=unit_groups(row.proposer)).exclude(email="").distinct().order_by("username")

def check_assignment(rule):
    from risk.ews_services import pairing_for
    if rule.unit_id not in unit_groups(rule.kri_setup.kri.proposer):
        raise ValidationError("Unit EWS tidak sesuai BPO KRI.")
    if not recipients(rule.kri_setup.kri).filter(pk=rule.pic_id).exists() or not rule.pic.is_staff or not rule.pic.has_perm("risk.change_ewsalert"):
        raise ValidationError("PIC harus staff aktif, anggota unit BPO dan mempunyai izin tindak lanjut EWS.")
    validate_email(rule.pic.email)
    pairing=pairing_for(rule)
    if not pairing or not pairing.is_staff or not pairing.has_perm("risk.change_ewsalert"):
        raise ValidationError("Perlu tepat satu Pairing Officer aktif (staff) dengan izin review EWS.")
    if pairing.pk==rule.pic_id:raise ValidationError("Pairing Officer dan PIC harus berbeda.")
    return pairing

def validate_binding(rule):
    if not rule.kri_setup_id or not rule.kri_activation or rule.metric_id or not rule.risk_id or not rule.unit_id or not rule.pic_id:
        raise ValidationError("Aturan KRI wajib terhubung ke setup monitoring tanpa RiskMetric.")
    setup=rule.kri_setup
    direction,warn,crit=valid_config(setup)
    if (rule.risk_id!=setup.kri.risk_id or rule.value_unit!=setup.config["unit"] or
        (rule.direction,rule.warning,rule.critical)!=(direction,warn,crit)):
        raise ValidationError("Aturan EWS tidak sesuai ambang BA.")
    if rule.active:check_assignment(rule)

def audit(user,rule,action,created=False):
    LogEntry.objects.create(user_id=user.pk,content_type=ContentType.objects.get_for_model(rule),object_id=str(rule.pk),
        object_repr=str(rule)[:200],action_flag=ADDITION if created else CHANGE,change_message=action)

@transaction.atomic
def activate(user,pk,data):
    if not allowed(user):raise PermissionDenied
    if data.get("confirm") is not True:raise ValidationError("Konfirmasi aktivasi MRK wajib.")
    row=mon.locked_row(pk)
    setup=Setup.objects.select_for_update().filter(kri=row).first()
    if not setup:raise ValidationError("Monitoring belum dikonfigurasi.")
    if data["token"]!=setup.subject_hash:raise ValidationError("Revisi berubah.")
    direction,warn,crit=valid_config(setup)
    rule=EWSRule.objects.select_for_update().filter(kri_setup=setup).first()
    if rule and rule.active:raise ValidationError("Aturan sudah aktif.")
    created=rule is None
    rule=rule or EWSRule(kri_setup=setup)
    rule.name=("KRI 2027 — "+row.code)[:200]
    rule.risk=row.risk;rule.metric=None;rule.unit=data["unit"];rule.pic=data["pic"]
    rule.source=SOURCE;rule.scenario="";rule.confidence="";rule.direction=direction
    rule.warning=warn;rule.critical=crit;rule.value_unit=setup.config["unit"]
    rule.max_age_days=366;rule.due_days=data["due_days"];rule.recommendation=data["recommendation"].strip()
    rule.active=True;rule.kri_activation=uuid4().hex
    rule.full_clean();rule.save()
    audit(user,rule,"Aktivasi EWS dari KRI terverifikasi, BA dan monitoring",created)
    # Existing EWS rule signal evaluates after commit. Explicit dashboard refresh available.
    return rule

@transaction.atomic
def deactivate(user,pk,token,reason):
    if not allowed(user):raise PermissionDenied
    row=mon.locked_row(pk)
    setup=Setup.objects.select_for_update().filter(kri=row).first()
    rule=EWSRule.objects.select_for_update().filter(kri_setup=setup,source=SOURCE).first() if setup else None
    if not rule or not rule.active or rule.kri_activation!=token or not reason.strip() or len(reason)>500:
        raise ValidationError("Aturan berubah atau alasan belum diisi.")
    rule.active=False;rule.save(update_fields=["active"])
    audit(user,rule,"Nonaktifkan EWS KRI: "+reason.strip())
    from risk.ews_services import evaluate_rule
    evaluate_rule(rule.pk)  # supersede pending/revision, keep approved internal follow-up
    return rule

def source_data(rule,today):
    data=dict(value=None,date=None,source_model="corporate_risk.KRIRealization",source_id=None,detail="",period="",kri_activation=rule.kri_activation)
    try:
        validate_binding(rule)
        setup=rule.kri_setup;c=setup.config
        data.update(kri_id=setup.kri_id,kri_code=setup.kri.code,ba_id=setup.agreement_id,thresholds=c["rules"],subject_hash=setup.subject_hash)
        p=latest_closed(c,setup.start_date,today)
        if not p:
            data["detail"]="Belum ada periode monitoring yang selesai.";return data
        a,b=p
        data.update(date=b.isoformat(),period=f"{a:%d/%m/%Y} — {b:%d/%m/%Y}")
        r=Real.objects.filter(setup=setup,period_start=a,period_end=b).defer("evidence_pdf").order_by("-attempt").first()
        if not r or r.state!="verified" or not r.reviewed_by_id or not r.reviewed_at or r.reviewed_by_id==r.submitted_by_id:
            data["detail"]="Realisasi periode terakhir belum terverifikasi MRK; data lama tidak digunakan.";return data
        if (today-b).days>rule.max_age_days:
            data["detail"]="Realisasi telah melewati umur maksimum.";return data
        # Revalidate period, status, and evidence before EWS consumes data.
        mon.validate_realization_integrity(setup, r, today=today)
        level=mapped_level(c,r.value)
        if level!={"Aman":"normal","Hati-hati":"watch","Bahaya":"critical"}.get(r.status):
            data["detail"]="Status realisasi tidak cocok dengan ambang BA.";return data
        data.update(value=r.value,source_id=r.pk,level=level,verified_at=r.reviewed_at.isoformat(),verified_by=r.reviewed_by_id,attempt=r.attempt)
    except (ValidationError,ValueError,KeyError,TypeError,ArithmeticError):
        data["detail"]="Konfigurasi KRI/EWS tidak valid; periksa pengaturan."
    return data
