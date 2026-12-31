"""Center uses the same V2 reports, gateway and daily reservation key."""
from hashlib import sha256
from django.conf import settings
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.utils import timezone

from risk.management.commands import prisma_mrk_wa_digest_v2 as v2
from risk.mrk_wa_models import MRKWhatsAppAudit, MRKWhatsAppSchedule, SECTIONS
from risk.mrk_wa_book_progress import (
    book_progress, compare_book, augment_message,
)

KEYS = tuple(k for k, _ in SECTIONS)
DEFAULT_DAYS = {'mc':[0], 'profile':[1,3], 'kri':[2,4]}
PROFILE_IDS = {2026:2, 2027:3}
DAYS = ('Senin','Selasa','Rabu','Kamis','Jumat','Sabtu','Minggu')

def can_access(user):
    # Restrict full corporate dataset until formal MRK role delegation exists.
    return bool(user.is_active and user.is_staff and user.is_superuser)

def digest(value):
    return sha256(value.encode('utf-8')).hexdigest()

def default_target():
    return str(getattr(settings, 'WHATSAPP_TARGET','') or '').strip()

def target_mask(value):
    value = str(value or '').strip()
    if not value: return 'Belum dikonfigurasi'
    return ('Grup ···' if '@' in value else '•••• ') + value.split('@')[0][-4:]

def gateway_ready():
    try: v2.single_target(default_target())
    except CommandError: return False
    return bool(str(getattr(settings,'FONNTE_TOKEN','') or '').strip())

def recipient_for(mode, test):
    if not str(getattr(settings,'FONNTE_TOKEN','') or '').strip():
        raise CommandError('Gateway belum dikonfigurasi.')
    if mode == 'official': return v2.single_target(default_target())
    if mode != 'test': raise CommandError('Mode tidak valid.')
    target = v2.single_target(test)
    if '@' in target or v2.canonical_target(target)==v2.canonical_target(default_target()):
        raise CommandError('Nomor uji pribadi harus berbeda dari penerima resmi.')
    return target

def now_wib(): return timezone.now().astimezone(v2.ZONE)

def sections_for(value):
    if value == 'all': return list(KEYS)
    if value in KEYS: return [value]
    raise CommandError('Jenis notifikasi tidak valid.')

def build_messages(sections):
    today=now_wib().date()
    if connection.vendor != 'sqlite' or connection.in_atomic_block:
        raise CommandError('Preview membutuhkan koneksi SQLite tanpa transaksi aktif.')
    with connection.cursor() as c:
        c.execute('PRAGMA query_only'); previous_query_only=c.fetchone()[0]
        c.execute('PRAGMA query_only=ON')
    messages=[]
    try:
        with transaction.atomic():
            for s in sections:
                year=2026 if s=='mc' else 2027
                if s in ('profile', 'kri'):
                    profiles=list(
                        v2.model('risk','ProfilRisikoKorporatSummary')
                        .objects.filter(
                            tahun=2027,
                            judul='Profil Risiko Korporat 2027 - Draft R7'
                        )[:2]
                    )
                    if len(profiles)!=1:
                        raise CommandError('Profil Risiko 2027 Draft R7 tidak unik atau tidak tersedia.')
                    p=profiles[0]
                else:
                    p=v2.find_profile(year,PROFILE_IDS[year])
                rows=v2.profile_items(p)
                if not rows: raise CommandError('Profil tidak berisi risiko.')
                rels=v2.relations(p); leaders=v2.leaders_map(rels)
                snapshot={}
                history_key=''
                if s=='mc': text=v2.mc_report(p,rows,leaders,today)
                elif s=='profile': text=v2.rp_report(p,rows,rels,leaders,progress_out=snapshot)
                else: text=v2.kri_report(p,rows,leaders,rels,progress_out=snapshot)
                if s=='profile' and snapshot.get('kind')=='profile':
                    snapshot['book_progress']=book_progress(p,rows)
                if snapshot:
                    from .mrk_wa_history import (
                        target_key,previous_snapshot,compare
                    )
                    history_key=target_key(default_target())
                    previous=previous_snapshot(s,p.pk,history_key)
                    text += '\n\n*Perkembangan Terakhir*\n'+compare(previous,snapshot)
                    if s=='kri' and 'bpo_readiness' in snapshot:
                        from .mrk_wa_bpo import compare_bpo
                        text += '\\n'+compare_bpo(
                            (previous or {}).get("bpo_readiness"),
                            snapshot["bpo_readiness"],
                        )

                    if s=='profile' and 'book_progress' in snapshot:
                        text += '\n'+compare_book(
                            (previous or {}).get('book_progress'),
                            snapshot['book_progress'],
                        )
                profile_link=v2.message_link(s,p.pk)
                if s=='kri' and 'bpo_readiness' in snapshot:
                    from .mrk_wa_bpo import dashboard_link
                    profile_link=dashboard_link(profile_link,p.pk)

                text += f'\n\nAkses PRISMA: {profile_link}\nBidang MRK | PT PLN Batam'
                if s=='profile' and 'book_progress' in snapshot:
                    text=augment_message(
                        text,
                        snapshot['book_progress'],
                        profile_link,
                        v2.MAX_MESSAGE,
                    )
                if s=='kri' and 'bpo_readiness' in snapshot:
                    from .mrk_wa_bpo import compact_message
                    text=compact_message(text,v2.MAX_MESSAGE)
                messages.append({'section':s,'profile':p.pk,'body':text,'length':len(text),'snapshot':snapshot,'target_hash':history_key})
    finally:
        with connection.cursor() as c: c.execute('PRAGMA query_only='+('ON' if previous_query_only else 'OFF'))
    return messages

def fingerprint(messages):
    import json
    return digest(json.dumps(
        messages,sort_keys=True,ensure_ascii=False,separators=(',',':')
    ))


def due(schedule, now):
    if not schedule.enabled or now.weekday() not in schedule.weekdays: return False
    return 0 <= now.hour*60+now.minute - (schedule.hour*60+schedule.minute) < 15

def validate_schedule(days,hour,minute,enabled):
    if not isinstance(days,list) or any(type(d) is not int or not 0<=d<=6 for d in days):
        raise CommandError('Hari tidak valid.')
    if type(hour) is not int or type(minute) is not int or not 0<=hour<=23 or not 0<=minute<=45 or minute%15:
        raise CommandError('Jam tidak valid (menit 00,15,30,45).')
    if enabled and not days: raise CommandError('Pilih minimal satu hari.')
    return sorted(set(days))

def send_messages(messages, recipient, mode, actor=None):
    if connection.in_atomic_block: raise CommandError('Pengiriman membutuhkan transaksi terpisah.')
    if any(m['length']>v2.MAX_MESSAGE for m in messages):
        raise CommandError('Pesan melebihi 3500 karakter; tidak ada pengiriman.')
    from risk.models import WhatsAppMonitoringDelivery
    from risk.services.whatsapp import send_fonnte_message
    from .mrk_wa_history import target_key
    if mode in ('official','scheduled'):
        key=target_key(recipient)
        if any(m.get('snapshot') and m.get('target_hash')!=key for m in messages):
            raise CommandError('Target laporan berubah; buat preview baru.')
    results=[]
    today=now_wib().date()
    for m in messages:
        audit=MRKWhatsAppAudit.objects.create(section=m['section'],mode=mode,status='PROCESSING',
             recipient_mask=target_mask(recipient),profile_id_used=m['profile'],actor=actor)
        try:
            status=v2.dispatch(m['section'],m['body'],m['profile'],recipient,today,
              delivery_model=WhatsAppMonitoringDelivery,sender=send_fonnte_message)
            audit.status='ACCEPTED' if status.startswith('ACCEPTED:') else 'SKIPPED'
        except Exception:
            audit.status='UNCONFIRMED'
        fields=['status','updated_at']
        if audit.status=='ACCEPTED' and mode in ('official','scheduled') and m.get('snapshot'):
            audit.progress_snapshot=m['snapshot']
            audit.progress_target_hash=m['target_hash']
            fields += ['progress_snapshot','progress_target_hash']
        audit.save(update_fields=fields)
        results.append((m['section'],audit.status))
        # Do not continue a batch after an uncertain result.
        if audit.status=='UNCONFIRMED': break
    return results
