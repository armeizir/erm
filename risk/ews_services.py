"""Deterministic evaluation. Approval is mandatory; signals never send email."""
import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from email.utils import parseaddr
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMessage, get_connection
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from .ews_models import EWSRule, EWSAlert, EWSEvent

class EWSError(Exception): pass

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()

def pairing_for(rule):
    from .models import PenugasanUnitBisnis
    rows = list(PenugasanUnitBisnis.objects.filter(unit_bisnis_id=rule.unit_id,
        peran='PAIRING_OFFICER', aktif=True, user__is_active=True).select_related('user')[:2])
    return rows[0].user if len(rows) == 1 else None

def classify(value, warning, critical, direction):
    if direction == 'high':
        return 'critical' if value >= critical else 'watch' if value >= warning else 'normal'
    return 'critical' if value <= critical else 'watch' if value <= warning else 'normal'

def source_data(rule, today):
    if rule.source == 'kri_realization':
        from corporate_risk.kri_ews import source_data as kri_source
        return kri_source(rule,today)
    if rule.kri_setup_id:
        return dict(value=None,date=None,source_model='',source_id=None,detail='Sumber aturan terikat KRI tidak valid.',period='')
    if rule.source in {'fx_deviation','fx_impact'}:
        from .ews_fx_services import fx_source_data
        return fx_source_data(rule,today)
    from corporate_risk.models import MonteCarloMetricHistory, MultiMetricMonteCarloResult
    from .models import RiskForecastResult
    data = {'value':None,'date':None,'source_model':'','source_id':None,'detail':'','period':''}
    if rule.source in {'actual','forecast'} and (not rule.metric_id or not rule.metric.is_active):
        data['detail'] = 'Metric belum dipilih atau nonaktif.'
        return data
    if rule.metric_id and rule.metric.corporate_risk_item_id != rule.risk_id:
        data['detail'] = 'Metric tidak cocok dengan risiko.'
        return data
    if rule.source == 'actual':
        row = MonteCarloMetricHistory.objects.filter(metric_id=rule.metric_id,
            tanggal_data__lte=today).order_by('-tanggal_data','-pk').first()
        if row:
            data.update(date=row.tanggal_data.isoformat(),source_id=row.pk,
                source_model='corporate_risk.MonteCarloMetricHistory',period=str(row.periode),updated_at=str(row.updated_at))
            if row.status != 'verified':
                data['detail'] = 'Data terbaru belum terverifikasi; tidak diganti dengan data lama.'
            else: data['value'] = str(row.metric_value)
    elif rule.source == 'forecast':
        scenario = Q(scenario_type=rule.scenario) if rule.scenario else Q(scenario_type='') | Q(scenario_type__isnull=True)
        confidence = Q(confidence_level=rule.confidence) if rule.confidence else Q(confidence_level='') | Q(confidence_level__isnull=True)
        row = RiskForecastResult.objects.filter(scenario,confidence,risk_metric_id=rule.metric_id,
            forecast_date__lte=today).order_by('-forecast_date','-updated_at','-pk').first()
        if row:
            data.update(value=str(row.forecast_value),date=row.forecast_date.isoformat(),source_id=row.pk,
                source_model='risk.RiskForecastResult',period=f'{row.period_start} — {row.period_end}',
                horizon_end=row.period_end.isoformat(),updated_at=str(row.updated_at))
            if row.period_end < today: data.update(value=None,detail='Horizon prediksi telah berakhir.')
    else:
        row = MultiMetricMonteCarloResult.objects.filter(corporate_risk_item_id=rule.risk_id,
            forecast_periode__tanggal_selesai__lte=today).select_related('forecast_periode').order_by(
            '-forecast_periode__tanggal_selesai','-updated_at','-pk').first()
        if row:
            field = {'baseline':'baseline_value','worst':'worst_case_value','best':'best_case_value',
                'probability':'probability_not_achieve_target','loss':'potential_loss'}.get(rule.source)
            value = getattr(row,field,None) if field else None
            data.update(value=str(value) if value is not None else None,
                date=row.forecast_periode.tanggal_selesai.isoformat(),source_id=row.pk,
                source_model='corporate_risk.MultiMetricMonteCarloResult',period=str(row.forecast_periode),
                calculated_at=str(row.updated_at))
            if rule.source == 'loss' and not row.simulation_snapshot and not row.metric_snapshot:
                data.update(value=None,detail='Potential loss tanpa snapshot perhitungan belum dapat dipakai.')
    if not data['date']: data['detail'] = data['detail'] or 'Data sumber belum tersedia.'
    elif (today-date.fromisoformat(data['date'])).days > rule.max_age_days:
        data.update(value=None,detail='Data melewati umur maksimum yang ditetapkan.')
    if data['value'] is not None:
        try:
            value = Decimal(data['value'])
            if not value.is_finite() or (rule.source == 'probability' and not 0 <= value <= 100): raise InvalidOperation
        except (InvalidOperation,ValueError,TypeError): data.update(value=None,detail='Nilai sumber tidak valid.')
    return data

def snapshot_for(rule, include_ai=True):
    data = source_data(rule,timezone.localdate())
    pairing = pairing_for(rule)
    level = 'insufficient' if data['value'] is None else (data['level'] if rule.source == 'kri_realization' else classify(Decimal(data['value']),rule.warning,rule.critical,rule.direction))
    snapshot = dict(rule=rule.name,risk_id=rule.risk_id,risk=str(rule.risk),unit_id=rule.unit_id,unit=str(rule.unit),
        metric_id=rule.metric_id,source=rule.source,scenario=rule.scenario,confidence=rule.confidence,
        direction=rule.direction,warning=str(rule.warning),critical=str(rule.critical),value_unit=rule.value_unit,
        max_age_days=rule.max_age_days,due_days=rule.due_days,recommendation=rule.recommendation,
        source_data=data,level=level,pic_id=rule.pic_id,
        pic_name=rule.pic.get_full_name().strip() or rule.pic.get_username(),recipient=rule.pic.email.strip(),
        pic_active=rule.pic.is_active,pairing_id=pairing.pk if pairing else None)
    label = {'normal':'Normal','watch':'Waspada','critical':'Kritis','insufficient':'Data Belum Memadai'}[level]
    snapshot['subject'] = f'[PRISMA EWS] {label} — {rule.name}'[:220].replace('\n',' ').replace('\r',' ')
    snapshot['body'] = '\n'.join([f"Yth. {snapshot['pic_name']},",'',f'Status: {label}',f'Risiko: {rule.risk}',
        f'Unit: {rule.unit}',f'Aturan: {rule.name}',f'Sumber: {rule.get_source_display()}',
        f"Nilai: {data['value'] if data['value'] is not None else 'Belum memadai'} {rule.value_unit}",
        f"Tanggal data: {data['date'] or '-'}",f"Periode/horizon: {data['period'] or '-'}",
        ('Ambang BA — Aman: {}; Hati-Hati: {}; Bahaya: {}'.format(*data.get('thresholds',['—','—','—'])) if rule.source == 'kri_realization' else f'Waspada: {rule.warning}; Kritis: {rule.critical}; arah: {rule.get_direction_display()}'),
        f"Catatan data: {data['detail'] or '-'}",'','Tindak lanjut yang diminta:',rule.recommendation,
        (f'Target tindak lanjut: {rule.due_days} hari kalender sejak persetujuan pairing.' if rule.source=='kri_realization' else f'Target tindak lanjut: {rule.due_days} hari kalender sejak email terkirim.'),
        'Catat tindak lanjut dan tautan eviden melalui menu EWS PRISMA.',
        ('EWS KRI: tindak lanjut internal setelah persetujuan Pairing Officer; email terkunci.' if rule.source=='kri_realization' else 'Peringatan dikirim setelah ditinjau dan disetujui Pairing Officer.')])
    if rule.source in {'fx_deviation','fx_impact'}:
        from .ews_fx_services import add_fx_body, add_saved_ai
        snapshot = add_fx_body(rule,snapshot)
        if include_ai:
            snapshot = add_saved_ai(rule,snapshot)
    return snapshot

def evaluate_rule(rule_id):
    from django.conf import settings as _raf_gate_settings
    if not getattr(_raf_gate_settings, "PRISMA_LEGACY_EWS_ENABLED", False):
        raise EWSError("Legacy EWS belum diaktifkan.")
    with transaction.atomic():
        rule = EWSRule.objects.select_for_update().select_related('risk','metric','unit','pic').get(pk=rule_id)
        if not rule.active:
            pending_states=['pending','revision'] if rule.source=='kri_realization' else ['pending','revision','approved']
            for alert in EWSAlert.objects.filter(rule=rule,state__in=pending_states):
                alert.state='superseded'; alert.save(update_fields=['state','updated_at'])
                EWSEvent.objects.create(alert=alert,action='disabled',detail='Aturan dinonaktifkan.')
            return None
        snapshot = snapshot_for(rule); key = digest(snapshot)
        pending_states=['pending','revision'] if rule.source=='kri_realization' else ['pending','revision','approved']
        for alert in EWSAlert.objects.filter(rule=rule,state__in=pending_states).exclude(fingerprint=key):
            alert.state='superseded'; alert.save(update_fields=['state','updated_at'])
            EWSEvent.objects.create(alert=alert,action='superseded',detail='Data, konfigurasi, atau penugasan berubah.')
        EWSRule.objects.filter(pk=rule.pk).update(last_level=snapshot['level'],
            last_detail=snapshot['source_data']['detail'][:250],checked_at=timezone.now())
        if snapshot['level']=='normal' or (rule.source == 'kri_realization' and snapshot['level']=='insufficient'): return None
        alert,created = EWSAlert.objects.get_or_create(rule=rule,fingerprint=key,defaults={
            'level':snapshot['level'],'snapshot':snapshot,'pairing_id':snapshot['pairing_id']})
        if created: EWSEvent.objects.create(alert=alert,action='detected',detail='Menunggu pairing; belum ada email ke PIC.')
        return alert

def can_review(user,alert):
    return bool(user.is_active and user.is_staff and user.has_perm('risk.change_ewsalert') and pairing_for(alert.rule)==user)

def review_alert(alert_id,user,action,note='',expected_fingerprint=None):
    if action not in {'approve','revision','reject','resubmit'}: raise EWSError('Tindakan tidak dikenal.')
    rule_id=EWSAlert.objects.values_list('rule_id',flat=True).get(pk=alert_id)
    with transaction.atomic():
        rule=EWSRule.objects.select_for_update().get(pk=rule_id)
        alert=EWSAlert.objects.select_for_update().get(pk=alert_id); alert.rule=rule
        if not can_review(user,alert): raise PermissionDenied
        if expected_fingerprint!=alert.fingerprint: raise EWSError('Halaman review berubah. Buka ulang.')
        if action=='resubmit':
            if alert.state!='revision': raise EWSError('Hanya status Perlu Perbaikan dapat diajukan ulang.')
        elif alert.state!='pending': raise EWSError('Peringatan tidak sedang menunggu review.')
        if not rule.active or digest(snapshot_for(rule))!=alert.fingerprint:
            raise EWSError('Data atau penugasan berubah. Evaluasi dan buka peringatan terbaru.')
        if action in {'revision','reject','resubmit'} and not note.strip(): raise EWSError('Catatan wajib diisi.')
        if action=='approve':
            if not rule.pic.is_active: raise EWSError('PIC nonaktif.')
            try: validate_email(alert.snapshot['recipient'])
            except ValidationError: raise EWSError('Email PIC belum valid.') from None
        alert.state={'approve':'approved','revision':'revision','reject':'rejected','resubmit':'pending'}[action]
        alert.review_note=note.strip(); alert.reviewed_by=user; alert.reviewed_at=timezone.now()
        if rule.source=='kri_realization' and action=='approve':
            alert.due_date=timezone.localdate()+timedelta(days=alert.snapshot['due_days'])
        alert.save(update_fields=['state','review_note','reviewed_by','reviewed_at','updated_at','due_date'])
        EWSEvent.objects.create(alert=alert,actor=user,action=action,detail=note.strip())
        return alert

def smtp_connection():
    from .models import AppSetting
    config=AppSetting.objects.filter(pk=1).first()
    if not config or not config.email_smtp_aktif: raise EWSError('SMTP PRISMA belum aktif.')
    if not config.email_host or not config.default_from_email: raise EWSError('Host/pengirim SMTP belum lengkap.')
    if config.email_use_tls and config.email_use_ssl: raise EWSError('TLS dan SSL tidak boleh aktif bersamaan.')
    try:
        validate_email(parseaddr(config.default_from_email)[1]); password=config.runtime_email_host_password
    except Exception: raise EWSError('Konfigurasi atau secret SMTP tidak dapat digunakan.') from None
    connection=get_connection('django.core.mail.backends.smtp.EmailBackend',host=config.email_host,
        port=config.email_port,username=config.email_host_user,password=password,
        use_tls=config.email_use_tls,use_ssl=config.email_use_ssl,timeout=15)
    return connection,config.default_from_email

def send_approved(alert_id):
    from django.conf import settings as _raf_gate_settings
    if not getattr(_raf_gate_settings, "PRISMA_LEGACY_EWS_ENABLED", False):
        raise EWSError("Legacy EWS belum diaktifkan.")
    rule_id=EWSAlert.objects.values_list('rule_id',flat=True).get(pk=alert_id)
    with transaction.atomic():
        rule=EWSRule.objects.select_for_update().get(pk=rule_id)
        alert=EWSAlert.objects.select_for_update().get(pk=alert_id); alert.rule=rule
        if alert.state!='approved': return False
        if rule.source == 'kri_realization' or rule.kri_setup_id:
            return False  # KRI delivery intentionally locked pending separate production authorization.
        if not rule.active or digest(snapshot_for(rule))!=alert.fingerprint or not alert.reviewed_by_id or not can_review(alert.reviewed_by,alert):
            alert.state='superseded'; alert.save(update_fields=['state','updated_at'])
            EWSEvent.objects.create(alert=alert,action='send_blocked',detail='Persetujuan atau data tidak lagi sesuai.')
            return False
        connection,sender=smtp_connection()
        # Commit claim before external delivery. Crashes cannot trigger an automatic duplicate.
        alert.state='sending'; alert.save(update_fields=['state','updated_at'])
        EWSEvent.objects.create(alert=alert,action='send_claimed')
        snapshot=dict(alert.snapshot)
    try:
        count=EmailMessage(subject=snapshot['subject'],body=snapshot['body'],from_email=sender,
            to=[snapshot['recipient']],connection=connection,
            headers={'Message-ID':f'<prisma-ews-{alert_id}-{alert.fingerprint[:20]}@prisma.local>'}).send(fail_silently=False)
        if count!=1: raise EWSError('SMTP tidak mengonfirmasi pengiriman.')
    except Exception as exc:
        with transaction.atomic():
            alert=EWSAlert.objects.select_for_update().get(pk=alert_id)
            alert.state='uncertain'; alert.save(update_fields=['state','updated_at'])
            EWSEvent.objects.create(alert=alert,action='delivery_uncertain',detail=type(exc).__name__+'; periksa SMTP. Tidak diulang otomatis.')
        return False
    with transaction.atomic():
        alert=EWSAlert.objects.select_for_update().get(pk=alert_id)
        alert.state='sent'; alert.sent_at=timezone.now()
        alert.due_date=timezone.localdate()+timedelta(days=snapshot['due_days'])
        alert.save(update_fields=['state','sent_at','due_date','updated_at'])
        EWSEvent.objects.create(alert=alert,action='sent',detail='SMTP menerima pesan; bukan bukti email dibaca.')
    return True

def update_followup(alert_id,user,text,evidence,state):
    with transaction.atomic():
        alert=EWSAlert.objects.select_for_update().select_related('rule').get(pk=alert_id)
        reviewer=can_review(user,alert)
        is_pic=user.is_active and user.pk==alert.snapshot.get('pic_id')
        if not user.has_perm('risk.change_ewsalert') or not (reviewer or is_pic): raise PermissionDenied
        if alert.state!='sent' and not (alert.rule.source=='kri_realization' and alert.state=='approved' and alert.due_date): raise EWSError('Tindak lanjut hanya untuk peringatan terkirim atau EWS KRI disetujui.')
        if alert.followup_state=='closed': raise EWSError('Tindak lanjut sudah ditutup pairing.')
        if state not in {'working','submitted','closed'} or (state=='closed' and not reviewer): raise PermissionDenied
        if not text.strip(): raise EWSError('Catatan tindak lanjut wajib diisi.')
        if evidence and not evidence.startswith('https://'): raise EWSError('Tautan eviden harus HTTPS.')
        alert.followup=text.strip(); alert.evidence_url=evidence; alert.followup_state=state
        # KRI internal tidak memerlukan timestamp pengiriman email.
        internal_kri = (
            alert.rule.source == 'kri_realization'
            and alert.state == 'approved'
            and alert.sent_at is None
        )
        alert.full_clean(
            exclude=['sent_at'] if internal_kri else None
        )
        alert.save(update_fields=['followup','evidence_url','followup_state','updated_at'])
        EWSEvent.objects.create(alert=alert,actor=user,action='followup_'+state,
            detail=json.dumps({'note':text.strip(),'evidence':evidence},ensure_ascii=False))
