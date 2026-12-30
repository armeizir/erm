"""Transactional outbox. No network I/O during approval."""
from urllib.parse import urlsplit
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.core.mail import EmailMultiAlternatives
from django.db import connection,transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from .approval_mail_models import BookApprovalMail
from .approval_models import BookApprovalRound

ROLES={'preparing':'preparer','verifying':'verifier','approving':'approver'}
LABELS={'preparing':'Konfirmasi penyusun diperlukan','verifying':'Verifikasi diperlukan',
        'approving':'Pengesahan diperlukan','returned':'Dikembalikan untuk revisi',
        'cancelled':'Putaran dibatalkan','approved':'Buku disahkan'}

def recipients(r,stage):
    if stage in ROLES:return set(r.roster.get(ROLES[stage],[]))
    if stage in ('returned','cancelled'):return set(r.roster.get('preparer',[]))|{r.created_by_id}
    if stage=='approved':return {uid for role in ROLES.values() for uid in r.roster.get(role,[])}|{r.created_by_id}
    raise ValueError('Tahap email tidak dikenal.')

def email_issue(user,email):
    if not user.is_active or not user.is_staff:return 'Akun tidak aktif atau bukan staf.'
    if not email:return 'Alamat email belum tersedia.'
    try:validate_email(email)
    except ValidationError:return 'Alamat email tidak valid.'
    if get_user_model().objects.filter(is_active=True,email__iexact=email).exclude(pk=user.pk).exists():
        return 'Alamat email digunakan oleh lebih dari satu akun aktif.'
    return ''

def queue_stage(r,stage):
    if not connection.in_atomic_block:raise RuntimeError('Antrean harus dibuat bersama transaksi workflow.')
    # No SMTP in this function. Existing rows are never overwritten/requeued.
    for u in get_user_model().objects.filter(pk__in=recipients(r,stage)).order_by('pk'):
        email=str(u.email or '').strip()
        issue=email_issue(u,email)
        BookApprovalMail.objects.get_or_create(round=r,recipient=u,stage=stage,
            defaults={'email':email if len(email)<=254 else '',
                      'state':'skipped' if issue or len(email)>254 else 'pending',
                      'detail':issue or ('Alamat email terlalu panjang.' if len(email)>254 else '')})

def allowed_base(value):
    value=str(value or '').strip().rstrip('/')
    p=urlsplit(value)
    allowed={str(x).lower().lstrip('.') for x in settings.ALLOWED_HOSTS if x!='*'}
    if p.scheme!='https' or not p.hostname or p.hostname.lower() not in allowed or p.username or p.password or p.path or p.query or p.fragment:
        raise ValueError('Base URL harus HTTPS dan hostname production tercantum eksplisit di ALLOWED_HOSTS.')
    try:
        if p.port not in (None,443):raise ValueError('Port base URL tidak valid.')
    except ValueError:raise ValueError('Port base URL tidak valid.') from None
    return value

def stale(item):
    r=item.round
    stage=item.stage
    expected='returned' if stage=='cancelled' else stage
    if r.state!=expected or r.book.approval_rounds.order_by('-pk').values_list('pk',flat=True).first()!=r.pk:
        return 'Tahap sudah berakhir atau putaran sudah berganti.'
    if stage=='cancelled' and not r.events.filter(action='cancel').exists():return 'Putaran tidak dibatalkan.'
    if stage=='returned' and not r.events.filter(action='return').exists():return 'Putaran tidak dikembalikan oleh aktor.'
    if item.recipient_id not in recipients(r,stage):return 'Akun bukan penerima tahap ini.'
    if stage in ROLES and r.events.filter(actor_id=item.recipient_id,action='approve').exists():
        return 'Aktor sudah menyetujui tahap.'
    current=str(item.recipient.email or '').strip()
    if current!=item.email:return 'Alamat email akun berubah setelah antrean dibuat.'
    return email_issue(item.recipient,current)

def make_message(item,base_url):
    r=item.round;b=r.book
    # Route is site-scoped. Do not include document contents, notes or PDF attachment.
    from riskproject.admin_site import risk_admin_site
    url=base_url+reverse(risk_admin_site.name+':risk_book_approval',args=[b.pk])
    title=LABELS[item.stage]
    subject=f'[PRISMA] Buku Profil Risiko {b.year} — {title}'
    body=f'Yth. {item.recipient.get_full_name() or item.recipient.get_username()},\n\n{title}.\nBuku: {b.title}\nRevisi: {b.edition}\n\nBuka PRISMA untuk informasi dan tindakan sesuai penugasan: {url}\n\nBidang MRK | PT PLN Batam'
    html=f'<div style="font-family:Arial,sans-serif;color:#173e4c"><h2 style="color:#155f73">PRISMA | Buku Profil Risiko {b.year}</h2><p>{escape(title)}</p><p><strong>{escape(b.title)}</strong><br>Revisi {escape(b.edition)}</p><p><a href="{escape(url)}" style="display:inline-block;padding:10px 16px;background:#155f73;color:white;text-decoration:none">Buka Workflow PRISMA</a></p><p>Bidang MRK | PT PLN Batam</p></div>'
    msg=EmailMultiAlternatives(subject,body,settings.DEFAULT_FROM_EMAIL,[item.email])
    msg.attach_alternative(html,'text/html')
    return msg

def dispatch_one(pk,base_url,*,sender=None):
    """Reserve once before SMTP. No auto retry after ambiguity or process death."""
    if connection.in_atomic_block:raise RuntimeError('SMTP membutuhkan transaksi terpisah.')
    with transaction.atomic():
        item=BookApprovalMail.objects.select_related('recipient','round','round__book').defer('round__final_pdf').filter(pk=pk,state='pending').first()
        if not item:return 'not_pending'
        issue=stale(item)
        if issue:
            updated=BookApprovalMail.objects.filter(pk=pk,state='pending').update(state='skipped',detail=issue,updated_at=timezone.now())
            return 'skipped' if updated else 'not_pending'
        now=timezone.now()
        claimed=BookApprovalMail.objects.filter(pk=pk,state='pending').update(state='sending',attempted_at=now,updated_at=now)
        if not claimed:return 'not_pending'
    try:
        msg=make_message(item,base_url)
        count=sender(msg) if sender else msg.send(fail_silently=False)
        if count!=1:raise RuntimeError('SMTP acceptance not confirmed.')
    except Exception:
        BookApprovalMail.objects.filter(pk=pk,state='sending').update(state='unconfirmed',detail='Penerimaan SMTP belum terkonfirmasi; cek log gateway. Jangan kirim ulang otomatis.',updated_at=timezone.now())
        return 'unconfirmed'
    now=timezone.now()
    BookApprovalMail.objects.filter(pk=pk,state='sending').update(state='accepted',detail='Diterima backend email; bukan bukti diterima atau dibaca pengguna.',sent_at=now,updated_at=now)
    return 'accepted'
