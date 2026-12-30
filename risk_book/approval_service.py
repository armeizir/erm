import hashlib,json
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.contrib.auth import get_user_model
from zoneinfo import ZoneInfo
from .models import RiskProfileBook, BookBlock
from .approval_models import BookApprovalRound,BookApprovalEvent,ACTIVE_STATES
from .approval_mail import queue_stage
from .structure import TEMPLATE
from .book_preview import prepare_book
from .book_export import narrative, pdf_export, ExportError

ROLES=('preparer','verifier','approver')
LABELS={'preparer':'Penyusun','verifier':'Verifikator','approver':'Pengesah','admin':'Administrator'}
STAGES={'preparing':'preparer','verifying':'verifier','approving':'approver'}
NEXT={'preparing':'verifying','verifying':'approving','approving':'approved'}
class ApprovalError(ValueError):pass

def current(book):
    return book.approval_rounds.defer('final_pdf').first()
def locked(book):
    return book.approval_rounds.filter(state__in=ACTIVE_STATES).exists()
def assert_editable(book):
    if locked(book):raise PermissionDenied('Buku terkunci dalam workflow pengesahan.')
def is_admin(user):
    return bool(user.is_active and user.is_staff and user.is_superuser)
def assigned(user,r):
    return bool(r and user.is_active and user.is_staff and any(user.pk in r.roster.get(role,[]) for role in ROLES))
def can_read(user,book):
    r=current(book)
    return is_admin(user) or bool(r and r.state in ACTIVE_STATES and assigned(user,r))
def can_act(user,r):
    role=STAGES.get(r.state) if r else None
    return bool(role and assigned(user,r) and user.pk in r.roster.get(role,[]) and not r.events.filter(actor=user,action='approve').exists())

def data_for(book):
    data=prepare_book(book,lambda s,b:'')
    items=[i for e in data['entries'] for i in e['blocks'] if i['block'].kind=='image']
    images={pk:(bytes(raw or b''),digest) for pk,raw,digest in BookBlock.objects.filter(
        pk__in=[i['block'].pk for i in items],section__book=book,is_active=True
    ).values_list('pk','image_data','image_sha256')}
    for i in items:
        raw,digest=images.get(i['block'].pk,(b'',''))
        if not raw or hashlib.sha256(raw).hexdigest()!=digest:
            raise ApprovalError('Integritas gambar tidak cocok.')
        i['image_bytes']=raw
    return data

def content_hash(book,data):
    payload={'book':{'id':book.pk,'title':book.title,'year':book.year,'edition':book.edition,
                     'profile':book.profile_id,'profile_label':str(book.profile)},'sections':[]}
    for e in data['entries']:
        s=e['section']
        payload['sections'].append({
            'id':s.pk,'code':s.code,'title':s.title,'position':s.position,'kind':s.kind,'required':s.required,
            'content':s.content,'source_note':s.source_note,'reviewed':s.reviewed,'version':s.version,
            'blocks':[{'id':i['block'].pk,'caption':i['block'].caption,'kind':i['block'].kind,
                       'source_note':i['block'].source_note,'position':i['block'].position,'rows':i['block'].rows,
                       'source_meta':i['block'].source_meta,'image_sha256':i['block'].image_sha256,
                       'version':i['block'].version} for i in e['blocks']]})
    return hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(',',':'),default=str).encode()).hexdigest()
def readiness(data):
    expected={x[0] for x in TEMPLATE}
    required={x[0] for x in TEMPLATE if x[3]}
    present={e['section'].code for e in data['entries']}
    missing=sorted(expected-present)
    for e in data['entries']:
        s=e['section']
        if s.code in required and (not s.required or not s.reviewed or not narrative(e['narrative'])):missing.append(s.code)
    return missing

def valid_roster(roster):
    if set(roster)!=set(ROLES):raise ApprovalError('Roster tidak lengkap.')
    all_ids=[uid for role in ROLES for uid in roster[role]]
    if any(not roster[k] or len(roster[k])>20 for k in ROLES) or len(set(all_ids))!=len(all_ids):
        raise ApprovalError('Setiap peran wajib diisi (maksimal 20), tanpa perangkapan aktor.')
    if get_user_model().objects.filter(pk__in=all_ids,is_active=True,is_staff=True).count()!=len(all_ids):
        raise ApprovalError('Seluruh aktor harus akun staf aktif.')

def log(r,user,role,action,note=''):
    return BookApprovalEvent.objects.create(round=r,actor=user,role=role,action=action,
        actor_name=(user.get_full_name().strip() or user.get_username())[:250],note=note)

@transaction.atomic
def start(book_id,user,roster,expected_hash,confirm):
    if not is_admin(user):raise PermissionDenied
    book=RiskProfileBook.objects.select_for_update().get(pk=book_id)
    assert_editable(book)
    if not confirm:raise ApprovalError('Konfirmasi diperlukan.')
    valid_roster(roster)
    data=data_for(book)
    missing=readiness(data)
    if missing:raise ApprovalError('Narasi wajib belum siap: '+', '.join(missing))
    digest=content_hash(book,data)
    if expected_hash!=digest:raise ApprovalError('Data berubah. Muat ulang halaman.')
    r=BookApprovalRound.objects.create(book=book,roster=roster,state='preparing',content_hash=digest,created_by=user)
    log(r,user,'admin','submit')
    queue_stage(r,'preparing')
    return r

@transaction.atomic
def act(book_id,user,uid,expected_hash,action,note,confirm,verification_url=None):
    book=RiskProfileBook.objects.select_for_update().get(pk=book_id)
    r=BookApprovalRound.objects.select_for_update().defer('final_pdf').filter(book=book).first()
    if not r or str(r.uid)!=str(uid):raise ApprovalError('Putaran berubah; muat ulang.')
    if not can_act(user,r):raise PermissionDenied
    if not confirm:raise ApprovalError('Konfirmasi diperlukan.')
    if action not in ('approve','return'):raise ApprovalError('Aksi tidak valid.')
    note=str(note or '').strip()
    if len(note)>1000:raise ApprovalError('Catatan maksimal 1000 karakter.')
    if expected_hash!=r.content_hash:raise ApprovalError('Token tidak sesuai.')
    role=STAGES[r.state]
    # Returned rounds may release a stale document; never approve a changed document.
    if action=='return':
        if not note:raise ApprovalError('Alasan pengembalian wajib diisi.')
        log(r,user,role,'return',note)
        r.state='returned';r.save(update_fields=['state','updated_at'])
        queue_stage(r,'returned')
        return r
    data=data_for(book)
    if content_hash(book,data)!=r.content_hash or readiness(data):
        raise ApprovalError('Konten atau kesiapan buku berubah. Kembalikan untuk revisi.')
    log(r,user,role,'approve',note)
    approved=set(r.events.filter(role=role,action='approve').values_list('actor_id',flat=True))
    if set(r.roster[role])!=approved:return r
    next_state=NEXT[r.state]
    if next_state=='approved':
        # Last approval and publication are committed together; any render error rolls both back.
        if not verification_url:raise ApprovalError('URL verifikasi tidak tersedia.')
        events=[{'role':LABELS[e.role],'name':e.actor_name,
                 'at':timezone.localtime(e.created_at,ZoneInfo('Asia/Jakarta')).strftime('%d-%m-%Y %H:%M WIB')}
                for e in r.events.filter(action='approve')]
        data['approval']={'uid':str(r.uid),'content_hash':r.content_hash,'url':verification_url,'events':events}
        from reportlab.platypus.doctemplate import LayoutError
        try:payload,_=pdf_export(book,data)
        except (ExportError,LayoutError) as exc:raise ApprovalError('PDF final belum berhasil disusun. Pengesahan tidak disimpan.') from exc
        if not payload.startswith(b'%PDF-'):raise ApprovalError('Hasil pengesahan PDF tidak valid.')
        r.final_pdf=payload;r.pdf_hash=hashlib.sha256(payload).hexdigest()
        r.verification_url=verification_url;r.finalized_at=timezone.now()
        r.state=next_state
        r.save(update_fields=['state','final_pdf','pdf_hash','verification_url','finalized_at','updated_at'])
    else:
        r.state=next_state;r.save(update_fields=['state','updated_at'])
    queue_stage(r,next_state)
    return r

@transaction.atomic
def cancel(book_id,user,uid,note,confirm):
    if not is_admin(user):raise PermissionDenied
    book=RiskProfileBook.objects.select_for_update().get(pk=book_id)
    r=BookApprovalRound.objects.select_for_update().defer('final_pdf').filter(book=book).first()
    if not r or str(r.uid)!=str(uid) or r.state not in STAGES:raise ApprovalError('Putaran tidak dapat dibatalkan.')
    note=str(note or '').strip()
    if not confirm or not note or len(note)>1000:raise ApprovalError('Konfirmasi dan alasan pembatalan wajib diisi.')
    log(r,user,'admin','cancel',note)
    r.state='returned';r.save(update_fields=['state','updated_at'])
    queue_stage(r,'cancelled')
    return r
