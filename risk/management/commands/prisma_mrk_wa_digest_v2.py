"""PRISMA MRK WA digest V2; default preview, explicit opt-in sending."""
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
from zoneinfo import ZoneInfo
import os
import re
from django.conf import settings
from django.urls import reverse, NoReverseMatch
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

MONTHS = ('Jan','Feb','Mar','Apr','Mei','Jun','Jul','Agu','Sep','Okt','Nov','Des')

def normalize(name):
    return ' '.join(str(name or '').upper().split())

def risk_label(r):
    return f"R{(r.no_risiko or r.no_item):02d}"

def months_label(ms):
    return ', '.join(MONTHS[m - 1] for m in ms) or '—'

def counts_label(counter):
    return '; '.join(f'{k}: {v}' for k,v in sorted(counter.items(), key=lambda x: (-x[1], x[0]))) or '—'

def model(app, name):
    return apps.get_model(app, name)

def find_profile(year, pk=None):
    qs = model('risk','ProfilRisikoKorporatSummary').objects.filter(tahun=year)
    if pk is not None:
        qs=qs.filter(pk=pk)
    rows=list(qs[:2])
    if len(rows)!=1:
        raise CommandError(f'Profil {year} tidak unik/tidak tersedia. Isi ID profil secara eksplisit.')
    return rows[0]

def profile_items(profile):
    return list(model('risk','ProfilRisikoKorporatItem').objects.filter(summary=profile)
        .select_related('matrix_cell_inheren__skala_dampak','matrix_cell_inheren__skala_probabilitas',
                        'matrix_cell_residual__skala_dampak','matrix_cell_residual__skala_probabilitas')
        .order_by('no_risiko','no_item','pk'))

def relations(profile):
    return list(model('risk','ProfilRisikoKorporatRelasiUnit').objects.filter(risiko_korporat__summary=profile)
                .select_related('unit_bisnis'))

def leaders_map(rels):
    result=defaultdict(set)
    for rel in rels:
        if rel.role=='leader':
            result[rel.risiko_korporat_id].add(rel.unit_bisnis.name)
    return result

def mc_report(profile, rows, leaders, as_of, detail=False):
    ids=[r.pk for r in rows]
    metric_model=model('corporate_risk','RiskMetric')
    metrics=list(metric_model.objects.filter(corporate_risk_item_id__in=ids,is_active=True))
    config=list(model('corporate_risk','MonteCarloKorporatConfig').objects.filter(corporate_risk_item_id__in=ids,is_active=True))
    mid=defaultdict(list)
    for m in metrics:
        mid[m.corporate_risk_item_id].append(m)
    cfg={m.corporate_risk_item_id:m for m in config}
    horizon=min(as_of.month,12)
    if as_of.year>2026: horizon=12
    prior=horizon-1
    out=[f'*PRISMA | Monte Carlo 2026*','Profil: '+profile.judul, f'Per {as_of:%d/%m/%Y}',
         'Cakupan: periode forecast bulanan Jan–Des 2026; hasil aktif multi-metric diprioritaskan.']
    completed=0; configured=0; no_config=[]; pending=[]; history=[]
    results={}
    for name in ('MultiMetricMonteCarloResult','MonteCarloKorporatResult'):
        d=defaultdict(set)
        qs=model('corporate_risk',name).objects.filter(corporate_risk_item_id__in=ids,
            forecast_periode__tanggal_selesai__year=2026,
            forecast_periode__tanggal_mulai__lte=as_of,created_at__date__lte=as_of
        ).select_related('forecast_periode')
        for res in qs:
            p=res.forecast_periode
            if p.tanggal_mulai.year==2026 and p.tanggal_mulai.month==p.tanggal_selesai.month:
                d[res.corporate_risk_item_id].add(p.tanggal_selesai.month)
        results[name]=d
    for r in rows:
        label=risk_label(r)+' ('+', '.join(sorted(leaders[r.pk]))+')' if leaders.get(r.pk) else risk_label(r)
        if not mid[r.pk] and r.pk not in cfg:
            no_config.append(label); continue
        configured+=1
        multi=bool(mid[r.pk])
        table='MultiMetricMonteCarloResult' if multi else 'MonteCarloKorporatResult'
        run=results[table][r.pk]
        if horizon in run: completed+=1
        missing=[m for m in range(1,prior+1) if m not in run]
        current='ada hasil' if horizon in run else 'belum ada hasil'
        if horizon not in run or (detail and missing):
            title=' '.join(str(r.peristiwa_risiko).split())
            latest=MONTHS[max(run)-1] if run else "belum ada"
            if detail:
                pending.append(f'• {label} — {title}: {MONTHS[horizon-1]} {current}; periode sebelumnya tanpa hasil: {months_label(missing)}; terakhir: {latest}')
            else:
                pending.append(f'• {label}: terakhir {latest}; {len(missing)} periode sebelumnya tanpa hasil')
        if multi and horizon not in run:
            hmodel=model('corporate_risk','MonteCarloMetricHistory')
            start=date(2026,horizon,1)
            from calendar import monthrange
            end=min(as_of,date(2026,horizon,monthrange(2026,horizon)[1]))
            if end >= start:
                m_ids=[m.pk for m in mid[r.pk]]
                good=set(hmodel.objects.filter(metric_id__in=m_ids,tanggal_data__range=(start,end),
                      status__in=('updated','verified')).values_list('metric_id',flat=True))
                lacking=len(set(m_ids)-good)
                if lacking: history.append(f'• {label}: {lacking}/{len(m_ids)} metric tanpa aktual berstatus updated/verified pada {MONTHS[horizon-1]}')
    out += [f'Risiko terdaftar: {len(rows)}; konfigurasi aktif: {configured}; ada hasil {MONTHS[horizon-1]}: {completed}.',
            '*Belum ada hasil periode berjalan*' if not detail else '*Belum ada hasil periode / gap historis*',*(pending or ['Tidak ada gap pada risiko terkonfigurasi.']),
            '*Belum dikonfigurasi / perlu konfirmasi metode kuantitatif*',', '.join(no_config) or 'Tidak ada.',
            '*Kelengkapan input multi-metric (indikasi)*',*(history or ['Tidak ada gap input yang terdeteksi pada risiko tanpa hasil yang diperiksa.']),
            'Catatan: tidak ada hasil bulanan bukan otomatis terlambat; jadwal dan kewajiban simulasi perlu konfirmasi. Data histori periode berjalan merupakan indikasi, bukan uji kelayakan model.']
    return '\n'.join(out)

def rp_report(profile, rows, rels, leaders, detail=False, progress_out=None):
    from risk_quality.corporate_profile import assess_item
    issues=Counter(); review=Counter(); findings=[]
    blocked_risks=0
    review_risks=0
    component_blocked=Counter()
    component_review=Counter()
    progress_records={}
    for r in rows:
        measurement=model('risk','RisikoInherenKuantitatif').objects.filter(risiko_korporat=r).first()
        f=assess_item(r,
            list(model('risk','ProfilRisikoKorporatPenyebab').objects.filter(risiko_korporat=r)),
            list(model('risk','RencanaPerlakuanRisikoKorporat').objects.filter(risiko_korporat=r)),
            [rel for rel in rels if rel.risiko_korporat_id==r.pk],
            measurement,True)
        if measurement is None:
            f.append(dict(field='Inheren kuantitatif',kind='review'))
        m=Counter(x['field'] for x in f if x['kind']=='missing')
        v=Counter(x['field'] for x in f if x['kind']=='review')
        issues.update(m);review.update(v)
        blocked_risks += bool(m)
        review_risks += bool(v)
        component_blocked.update(m.keys())
        component_review.update(v.keys())
        progress_records[str(r.pk)]={
            'missing':sorted(m.keys()),
            'review':sorted(v.keys()),
        }
        if f:
            leader=", ".join(sorted(leaders.get(r.pk,[]))) or "Leader belum tercatat"
            if detail:
                findings.append(f'• {risk_label(r)} | {leader} | Kurang: {counts_label(m)} | Review: {counts_label(v)}')
            else:
                top=', '.join(k for k,_ in sorted(m.items(),key=lambda x:(-x[1],x[0]))[:2])
                findings.append(f'• {risk_label(r)} | {leader} | Wajib {sum(m.values())}, review {sum(v.values())}'+(f'; prioritas: {top}' if top else ''))
    if progress_out is not None:
        progress_out.update(
            version=1,kind='profile',records=progress_records
        )
    from risk.mrk_wa_progress import pct

    progress = [
        '*Ringkasan Kelengkapan Profil*',
        f'Risiko bebas kekurangan wajib: {len(rows)-blocked_risks}/{len(rows)} ({pct(len(rows)-blocked_risks,len(rows))})',
        f'Risiko tanpa temuan aturan: {len(rows)-len(findings)}/{len(rows)} ({pct(len(rows)-len(findings),len(rows))})',
        f'Risiko dengan temuan wajib: {blocked_risks}',
        f'Risiko dengan temuan review: {review_risks}',
        f'Risk Leader tercatat: {sum(bool(leaders.get(r.pk)) for r in rows)}/{len(rows)} ({pct(sum(bool(leaders.get(r.pk)) for r in rows),len(rows))})',
        '',
        '*Prioritas Perbaikan*',
    ]

    advice = {
        'Kategori risiko': 'Lengkapi kategori risiko.',
        'Penyebab risiko': 'Lengkapi penyebab dan pemilik risiko.',
        'Sasaran KBUMN': 'Hubungkan sasaran KBUMN.',
        'Taksonomi T2/T3': 'Lengkapi pemetaan taksonomi.',
        'Inheren': 'Lengkapi penilaian inheren.',
        'Residual': 'Lengkapi penilaian residual.',
        'Sasaran korporat': 'Hubungkan sasaran korporat.',
    }

    for name, count in sorted(
        component_blocked.items(),
        key=lambda x: (-x[1],x[0])
    ):
        progress.append(
            f'• {name}: {count}/{len(rows)} risiko '
            f'({pct(count,len(rows))}) perlu dilengkapi. '
            + advice.get(name,'Lengkapi dan review MRK.')
        )

    if not component_blocked:
        progress.append('Tidak ada kekurangan wajib.')

    progress.append('')

    return '\n'.join([f'*PRISMA | Progress Profil Risiko 2027*',f'{profile.judul} | Status: {profile.status}',
        *progress,
        f'Risiko: {len(rows)}; dengan temuan: {len(findings)}; tanpa temuan aturan: {len(rows)-len(findings)}.',
        f'Kekurangan wajib ({sum(issues.values())} temuan): {counts_label(issues)}',
        f'Perlu review ({sum(review.values())} temuan): {counts_label(review)}',
        *findings,'Catatan: satu risiko dapat memiliki beberapa temuan. Tanpa temuan tidak berarti disahkan; pemeriksaan menggunakan RPQR yang tersedia.'])

def kri_report(profile, rows, leaders, rels, detail=False, progress_out=None):
    from corporate_risk.kri_quality import severity_checks
    from corporate_risk.kri_readiness_data import summary,group_report
    from corporate_risk.kri_readiness_views import workflow_map
    draft=list(model('corporate_risk','CorporateKRIDraft').objects.filter(risk__summary=profile)
        .select_related('risk').prefetch_related('agreement_items').order_by('proposer','risk_id','code'))
    if len(draft)>2000: raise CommandError('Jumlah KRI melampaui batas dashboard 2000.')
    quality_rows=[dict(row=r,quality=severity_checks(r,draft)) for r in draft]
    report=summary(quality_rows)
    groups=group_report([dict(row=r) for r in draft])
    available,states=workflow_map(draft)
    from corporate_risk.kri_takeout_state import excluded
    active=[r for r in draft if not excluded(r)]
    from risk.mrk_wa_bpo import (
        build_readiness,
        readiness_snapshot,
        integrate_lines,
    )
    bpo_readiness = build_readiness(draft, profile.tahun)

    if progress_out is not None:
        from risk.mrk_wa_history import kri_snapshot
        progress_out.update(kri_snapshot(quality_rows,active))
        progress_out["bpo_readiness"] = readiness_snapshot(
            bpo_readiness, active
        )

    pairs={(r.risk_id,normalize(r.proposer)) for r in active}
    existing={normalize(r.proposer) for r in active}
    gaps=[]; no_draft_units=set(); unknown=[]
    for r in rows:
        if not leaders.get(r.pk):
            unknown.append(risk_label(r))
        for name in sorted(leaders.get(r.pk,[])):
            if (r.pk,normalize(name)) not in pairs:
                gaps.append(f'{risk_label(r)} — {name}')
                if normalize(name) not in existing: no_draft_units.add(name)
    related={rel.unit_bisnis.name for rel in rels}
    related.update(c.pemilik_risiko.name for c in model('risk','ProfilRisikoKorporatPenyebab').objects.filter(
        risiko_korporat__summary=profile,pemilik_risiko__isnull=False).select_related('pemilik_risiko'))
    other=sorted(n for n in related if normalize(n) not in existing and normalize(n) not in {normalize(u) for u in no_draft_units})
    covered={r.risk_id for r in active}
    with_kri=[risk_label(r) for r in rows if r.pk in covered]
    without_kri=[risk_label(r) for r in rows if r.pk not in covered]
    no_leader_text='Belum dapat dievaluasi: Risk Leader belum tercatat.' if len(unknown)==len(rows) and rows else 'Tidak terdeteksi pada relasi yang tersedia.'
    out=['*PRISMA | Progress KRI 2027*', profile.judul,
         f'Total draft: {report["total"]} | Usul takeout: {report["takeout"]}',
         counts_label(Counter({s["label"]:s["count"] for s in report["states"]})),
         f'Risiko dengan KRI non-takeout ({len(with_kri)}/{len(rows)}): '+(', '.join(with_kri) or 'Tidak ada.'),
         f'Risiko tanpa KRI non-takeout ({len(without_kri)}/{len(rows)}): '+(', '.join(without_kri) or 'Tidak ada.'),
         '*Kekurangan KRI (jumlah indikator per pemeriksaan)*',
         *[f'• {i["label"]}: wajib {i["block"]}, review {i["review"]}' for i in report['issues']],
         '*Progress per BPO pengusul*',
         *[f'• {u["proposer"]}: {u["total"]} draft | perlu dilengkapi {u["block"]} | review {u["review"]} | siap review {u["ready"]} | takeout {u["takeout"]}' for u in report['units']],
         '*Bobot kelompok perlu review*',
         *([f'• R{g["risk"]} {g["proposer"]}/{g["domain"]}: {g["total"]:.2f}% (bobot tidak valid: {g["missing"]})' for g in groups if g['review']] or ['Tidak ada.']),
         '*Workflow dan BA (jumlah indikator)*',counts_label(Counter(states.values())),
         '*Risk Leader tanpa KRI selain usul takeout*',', '.join(sorted(no_draft_units)) or no_leader_text,
         '*Gap KRI per pasangan risiko — Risk Leader*',*(gaps or [no_leader_text]),
         '*Unit terkait lainnya tanpa draft KRI (konfirmasi cakupan)*',', '.join(other) or 'Tidak terdeteksi.',
         'Risiko belum dapat dinilai cakupan KRI per Risk Leader: '+(', '.join(unknown) or 'Tidak ada.'),
         'Pencocokan nama BPO menggunakan nama persis (kapital/spasi diabaikan). Alias, tanggung jawab supporting, dan pengecualian perlu konfirmasi MRK. Status siap review bukan persetujuan BA atau aktivasi EWS.']
    from risk.mrk_wa_progress import (
        kri_progress,
        kri_progress_lines,
    )
    wa_progress = kri_progress(quality_rows, active)

    progress_lines = integrate_lines(
        kri_progress_lines(quality_rows, active),
        bpo_readiness,
        wa_progress["bpos"],
    )

    if detail:
        out[2:2] = progress_lines
    else:
        from risk.mrk_wa_progress import pct
        out = [
            '*PRISMA | Progress KRI 2027*',
            profile.judul,
            *progress_lines,
            '',
            '*Cakupan dan Tata Kelola*',
            f'Total draft: {len(draft)}',
            f'Risiko tercakup KRI: {len(covered)}/{len(rows)} ({pct(len(covered),len(rows))})',
            f'Usul Take Out: {report["takeout"]}',
            f'Kelompok bobot perlu review: {sum(bool(g["review"]) for g in groups)}',
            f'Risiko tanpa Risk Leader: {len(unknown)}',
            'Workflow/BA: '+counts_label(Counter(states.values())),
            'Rincian indikator dan gap Risk Leader: lihat dashboard PRISMA.',
        ]
    return '\n'.join(out)


# Internal per-message cap: fail closed; do not silently truncate or split.
MAX_MESSAGE = 3500
SCHEDULE = {'mc': {0}, 'profile': {1,3}, 'kri': {2,4}}
ZONE = ZoneInfo('Asia/Jakarta')
ROUTES = {
    'mc': 'admin:corporate_risk_multimetricmontecarloresult_changelist',
    'profile': 'admin:risk_profilrisikokorporatsummary_change',
    'kri': 'admin:corporate_risk_corporatekridraft_changelist',
}

def schedule_due(section, now, enabled):
    return section in enabled and now.weekday() in SCHEDULE[section] and now.hour == 8

def canonical_target(recipient):
    canonical = recipient.strip()
    if canonical.startswith('+'):
        canonical = canonical[1:]
    if canonical.startswith('0') and canonical.isdigit():
        canonical = '62' + canonical[1:]
    return canonical

def delivery_key(section, recipient, today, profile_pk):
    digest = sha256(canonical_target(recipient).encode()).hexdigest()[:32]
    # One reservation per type/profile/recipient/date. Different from legacy keys.
    return f'mrk-digest-v2:{section}:{profile_pk}:{digest}:{today.isoformat()}'

def single_target(value):
    value = str(value or '').strip()
    if not re.fullmatch(r'(?:\+?[0-9]{8,20}|[0-9-]{8,40}@g\.us)', value):
        raise CommandError('Target harus satu nomor atau satu ID grup WhatsApp; bukan daftar penerima.')
    return value

def message_link(section, profile_pk):
    # Known PRISMA production domain; explicit override only if approved.
    base = os.environ.get('PRISMA_MRK_WA_BASE_URL','https://erm.plnbatam.com').rstrip('/')
    from urllib.parse import urlsplit
    parsed=urlsplit(base)
    if (parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password
        or parsed.query or parsed.fragment or parsed.path):
        raise CommandError('PRISMA_MRK_WA_BASE_URL harus origin HTTPS tanpa path/kredensial.')
    try:
        path=reverse(ROUTES[section],args=[profile_pk] if section=='profile' else None)
    except NoReverseMatch:
        path=reverse('admin:index')
    return base+path

def dispatch(section, text, profile_pk, recipient, today, *, delivery_model, sender):
    """Reserve before network I/O. On ambiguous failure keep reservation.
    Legacy log has no status field; this prefix denotes an attempt/reservation,
    not delivery or read receipt. Never automatically retry."""
    key=delivery_key(section,recipient,today,profile_pk)
    if connection.in_atomic_block:
        raise CommandError('Pengiriman tidak boleh berjalan dalam transaksi aktif.')
    with transaction.atomic():
        _, created=delivery_model.objects.get_or_create(
            delivery_key=key,
            defaults={'recipient':recipient,'report_year':2026 if section=='mc' else 2027,
                      'report_month': min(today.month,12) if section=='mc' and today.year==2026 else (12 if section=='mc' else None)})
    if not created:
        return 'SKIP: reservasi pengiriman sudah ada hari ini.'
    try:
        result=sender(text,target=recipient)
        if not isinstance(result,dict) or result.get('status') is not True:
            raise RuntimeError('Respons gateway tidak memastikan penerimaan.')
    except Exception:
        # Do not disclose provider headers, payload, recipient, or secret.
        raise CommandError(f'{section}: penerimaan WA belum terkonfirmasi; reservasi dipertahankan. '
                           'Periksa dashboard Fonnte sebelum tindakan manual.') from None
    return 'ACCEPTED: Fonnte melaporkan status true; bukan bukti pesan dibaca/diterima perangkat.'

class Command(BaseCommand):
    help='Preview atau kirim digest MRK; pengiriman selalu membutuhkan opt-in.'
    def add_arguments(self, parser):
        parser.add_argument('--profile-2026',type=int)
        parser.add_argument('--profile-2027',type=int)
        parser.add_argument('--section',choices=['all','mc','profile','kri'],default='all')
        parser.add_argument('--detail',action='store_true',help='Preview detail; tidak dikirim.')
        parser.add_argument('--send',action='store_true',help='Opt-in pengiriman riil.')
        group=parser.add_mutually_exclusive_group()
        group.add_argument('--test-target',action='store_true',help='Ambil target dari PRISMA_MRK_WA_TEST_TARGET.')
        group.add_argument('--default-target',action='store_true',help='Pakai WHATSAPP_TARGET existing.')
        parser.add_argument('--scheduled',action='store_true',help='Cek jadwal WIB dan whitelist env; harus --send --default-target.')
    def handle(self,*args,**o):
        now=timezone.now().astimezone(ZONE)
        today=now.date()
        if today.year<2026: raise CommandError('Tanggal sistem sebelum 2026.')
        if o['send'] and (o['detail'] or not (o['test_target'] or o['default_target'])):
            raise CommandError('--send memerlukan --test-target atau --default-target; --detail hanya preview.')
        if not o['send'] and (o['test_target'] or o['default_target'] or o['scheduled']):
            raise CommandError('Opsi target/jadwal membutuhkan --send.')
        sections=list(SCHEDULE) if o['section']=='all' else [o['section']]
        if o['scheduled']:
            if not (o['send'] and o['default_target']):
                raise CommandError('Jadwal memerlukan --send --default-target.')
            enabled=set(os.environ.get('PRISMA_MRK_WA_ENABLED','').lower().replace(',',' ').split())
            if enabled-set(SCHEDULE):
                raise CommandError('PRISMA_MRK_WA_ENABLED hanya boleh mc,profile,kri.')
            sections=[s for s in sections if schedule_due(s,now,enabled)]
            if not sections:
                self.stdout.write('SKIP: jadwal atau aktivasi tidak memenuhi syarat.')
                return
        recipient=None
        if o['send']:
            if not str(getattr(settings,'FONNTE_TOKEN','') or '').strip():
                raise CommandError('FONNTE_TOKEN belum tersedia.')
            recipient=single_target(os.environ.get('PRISMA_MRK_WA_TEST_TARGET') if o['test_target']
                                    else getattr(settings,'WHATSAPP_TARGET',''))
            if o['test_target']:
                # Test is always a single personal number, not the existing group.
                if '@' in recipient or canonical_target(recipient)==canonical_target(str(getattr(settings,'WHATSAPP_TARGET','') or '')):
                    raise CommandError('Target uji harus nomor pribadi berbeda dari target existing.')
        if connection.vendor!='sqlite': raise CommandError('Patch ini hanya menggunakan SQLite; hentikan.')
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA query_only')
            previous=cursor.fetchone()[0]
            cursor.execute('PRAGMA query_only=ON')
        reports=[]
        try:
            with transaction.atomic():
                if 'mc' in sections:
                    p=find_profile(2026,o['profile_2026'])
                    rows=profile_items(p)
                    if not rows: raise CommandError('Profil 2026 tidak berisi risiko.')
                    reports.append(('mc',p.pk,mc_report(p,rows,leaders_map(relations(p)),today,o['detail'])))
                if 'profile' in sections or 'kri' in sections:
                    p=find_profile(2027,o['profile_2027'])
                    rows=profile_items(p);rels=relations(p);leaders=leaders_map(rels)
                    if not rows: raise CommandError('Profil 2027 tidak berisi risiko.')
                    if 'profile' in sections: reports.append(('profile',p.pk,rp_report(p,rows,rels,leaders,o['detail'])))
                    if 'kri' in sections: reports.append(('kri',p.pk,kri_report(p,rows,leaders,rels,o['detail'])))
        finally:
            with connection.cursor() as cursor:
                cursor.execute('PRAGMA query_only='+('ON' if previous else 'OFF'))
        messages=[(section,pk,text+f'\n\nAkses PRISMA: {message_link(section,pk)}\nBidang MRK | PT PLN Batam') for section,pk,text in reports]
        if not o['send']:
            for section,pk,text in messages:
                self.stdout.write(f'\n--- {section.upper()} ({len(text)} karakter) ---\n{text}')
                if len(text)>MAX_MESSAGE: self.stdout.write('INFO: melebihi batas internal pengiriman; detail hanya preview.')
            self.stdout.write('[PASS] PREVIEW ONLY — tidak ada WA dikirim atau log dibuat.')
            return
        if previous:
            raise CommandError('Database awal dalam mode read-only; kirim dibatalkan.')
        if any(len(text)>MAX_MESSAGE for _,_,text in messages):
            raise CommandError('Pesan melebihi batas internal 3500 karakter; tidak ada WA dikirim. Lakukan preview dan sesuaikan format.')
        from risk.models import WhatsAppMonitoringDelivery
        from risk.services.whatsapp import send_fonnte_message
        for section,pk,text in messages:
            status=dispatch(section,text,pk,recipient,today,delivery_model=WhatsAppMonitoringDelivery,sender=send_fonnte_message)
            self.stdout.write(f'{section.upper()}: {status}')
