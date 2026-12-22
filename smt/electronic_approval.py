"""Transactional electronic approvals; the PDF is evidence of an internal decision."""
import hashlib
import json
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from .models import Document, ApprovalRound, ApprovalEvent, ApprovalMail
from .approval_positions import current_positions, holds_position
from .multi_approval import extra_preparers, positions, name_of

OPEN = ('preparing', 'verifying', 'approving')
PHASE_ROLE = {'preparing': 'penyusun', 'verifying': 'verifikator', 'approving': 'pengesah'}
LABEL = {'preparing':'Menunggu Penyusun', 'verifying':'Menunggu Verifikator',
         'approving':'Menunggu Pengesah', 'approved':'Disahkan', 'returned':'Dikembalikan'}


def latest(document):
    return ApprovalRound.objects.filter(document_id=document.pk).defer('final_pdf').order_by('-pk').first()


def locked(document):
    return ApprovalRound.objects.filter(document_id=document.pk, state__in=OPEN).exists()


def model_permission(document, user):
    model = 'prosedurintegrasi' if document.jenis == 'PI' else 'instruksikerja'
    return bool(user.is_active and user.is_staff and user.has_perm('smt.change_' + model))


def content_hash(document):
    # Sign the precise revision content, not mutable approval metadata.
    fields = ('jenis', 'nomor', 'judul', 'unit_pemilik_id', 'revisi',
              'prosedur_induk_id', 'revisi_sebelumnya_id', 'tujuan', 'ruang_lingkup',
              'referensi', 'tanggung_jawab', 'langkah_kerja', 'catatan_revisi',
              'penyusun_user_id', 'penyusun_nama', 'penyusun_jabatan',
              'verifikator_jabatan', 'pengesah_jabatan', 'approval_team')
    data = {key: getattr(document, key) for key in fields}
    data['revisions'] = list(document.daftar_perubahan.order_by('urutan','pk').values(
        'revisi','tanggal_berlaku','uraian','urutan'))
    data['attachments'] = []
    total = 0
    for attachment in document.lampiran.order_by('pk'):
        digest = hashlib.sha256()
        try:
            with attachment.berkas.open('rb') as stream:
                while chunk := stream.read(1024 * 1024):
                    total += len(chunk)
                    if total > 250 * 1024 * 1024:
                        raise ValidationError('Total lampiran melebihi 250 MB; hubungi administrator.')
                    digest.update(chunk)
        except OSError as exc:
            raise ValidationError('Berkas lampiran tidak dapat diperiksa. Perbaiki sebelum pengajuan.') from exc
        data['attachments'].append([attachment.pk, attachment.nama, attachment.jenis,
                                    attachment.berkas.name, digest.hexdigest()])
    diagram = document.process_diagrams.first()
    if diagram:
        if diagram.include_pdf and not diagram.preview_png:
            raise ValidationError('Diagram yang disertakan dalam PDF belum memiliki preview PNG.')
        data['diagram'] = [diagram.version, diagram.xml, diagram.include_pdf, diagram.placement,
                           diagram.orientation, hashlib.sha256(bytes(diagram.preview_png or b'')).hexdigest()]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), default=str).encode('utf-8')).hexdigest()


def roster_for(document):
    if not document.penyusun_user_id or not document.verifikator_jabatan or not document.pengesah_jabatan:
        raise ValidationError('Pilih Penyusun, Verifikator, dan Pengesah terlebih dahulu.')
    User = get_user_model()
    actors = []
    ids = set()

    def add(user, role, position):
        uid = str(user.pk)
        if uid in ids:
            raise ValidationError('Penyusun, Verifikator dan Pengesah harus orang berbeda.')
        if not model_permission(document, user):
            raise ValidationError('Salah satu pejabat belum aktif atau belum memiliki izin perubahan PI/IK.')
        try:
            validate_email(user.email)
        except ValidationError:
            raise ValidationError('Email salah satu pejabat belum valid. Lengkapi email pengguna.')
        ids.add(uid)
        actors.append(dict(user_id=uid, name=name_of(user), position=position or '',
                           email=user.email, role=role))

    add(document.penyusun_user, 'penyusun', document.penyusun_jabatan)
    for row in extra_preparers(document):
        user = User.objects.filter(pk=row['user_id']).first()
        if not user:
            raise ValidationError('Penyusun tambahan tidak ditemukan.')
        add(user, 'penyusun', row['position'])
    for role, titles in [('verifikator', positions(document)), ('pengesah', [document.pengesah_jabatan])]:
        for title in titles:
            holders = list(current_positions().filter(jabatan=title).values_list('user_id', flat=True).distinct()[:2])
            if len(holders) != 1:
                raise ValidationError(f'Jabatan {title} harus memiliki tepat satu pemegang aktif. Periksa Riwayat Jabatan.')
            add(User.objects.get(pk=holders[0]), role, title)
    return actors


def eligible(document, person, user):
    return (str(user.pk) == person['user_id'] and model_permission(document, user)
            and (person['role'] == 'penyusun' or holds_position(user, person['position'])))


def pending(round):
    role = PHASE_ROLE.get(round.state)
    signed = set(str(pk) for pk in round.events.filter(action='sign').values_list('actor_id', flat=True))
    return [row for row in round.roster if row['role'] == role and row['user_id'] not in signed]


def actor_row(round, actor):
    return next((row for row in round.roster if row['user_id'] == str(actor.pk)), None)


def queue(round, stage, people):
    document = round.document
    labels = dict(LABEL, approved='Dokumen disahkan', returned='Dokumen dikembalikan')
    returned = round.events.filter(action='return').order_by('-pk').first() if stage == 'returned' else None
    return_note = f'Catatan pengembalian: {returned.note}\n\n' if returned else ''
    for person in people:
        ApprovalMail.objects.get_or_create(round=round, recipient_id=person['user_id'], stage=stage,
            defaults={'email':person['email'], 'subject':f'PRISMA SMT - {labels[stage]}',
                      'body': f'Yth. {person["name"]},\n\n{labels[stage]}.\n'
                              f'Nomor: {document.nomor}\nRevisi: {document.revisi}\n'
                              f'Buka PRISMA (login diperlukan): {round.url}\n\n'
                              f'{return_note}Notifikasi internal PRISMA. Jangan teruskan email ini.'})


def advance(round, state):
    ApprovalMail.objects.filter(round=round, state='queued', stage=round.state).update(state='skipped')
    round.state = state
    round.save(update_fields=['state','updated_at'])
    if state in OPEN:
        queue(round, state, pending(round))
    else:
        queue(round, state, round.roster if state == 'approved' else
              [p for p in round.roster if p['role'] == 'penyusun'])


def reset_document(document):
    # Keep previous actions in ApprovalEvent. Existing date fields are compatibility metadata only.
    Document.objects.filter(pk=document.pk).update(status='draft', approval_progress={},
        verifikator_tanggal=None, pengesah_tanggal=None, penyusun_tanggal=None,
        verifikator_user_id=None, pengesah_user_id=None, verifikator_nama='', pengesah_nama='',
        diperbarui_pada=timezone.now())
    document.refresh_from_db()


def set_stamp(round, document):
    round.stamp = document.diperbarui_pada.isoformat()
    round.save(update_fields=['stamp','updated_at'])


def event(round, person, actor, action, note=''):
    return ApprovalEvent.objects.create(round=round, actor=actor, role=person['role'],
        action=action, name=person['name'], position=person['position'], note=note)


def allowed_url(path):
    import os
    # Only the existing corporate HTTPS origin or explicit loopback in dev.
    dev = settings.SETTINGS_MODULE == 'riskproject.settings.dev'
    base = os.environ.get('PRISMA_SMT_APPROVAL_BASE_URL',
                          'http://127.0.0.1:8000' if dev else 'https://erm.plnbatam.com')
    if base not in ({'http://127.0.0.1:8000','http://localhost:8000'} if dev else {'https://erm.plnbatam.com'}):
        raise ValidationError('Base URL persetujuan SMT tidak valid.')
    if not path.startswith('/') or path.startswith('//'):
        raise ValidationError('URL workflow tidak valid.')
    return base + path


@transaction.atomic
def start(document_id, actor, expected_stamp, url):
    document = Document.objects.select_for_update().get(pk=document_id)
    if document.status not in ('draft','review') or locked(document):
        raise ValidationError('Dokumen tidak dapat diajukan atau sudah dalam proses.')
    if document.diperbarui_pada.isoformat() != expected_stamp:
        raise ValidationError('Dokumen berubah; muat ulang dan periksa PDF.')
    if str(document.penyusun_user_id) != str(actor.pk) or not model_permission(document, actor):
        raise ValidationError('Hanya Penyusun utama yang dapat mengajukan.')
    roster = roster_for(document)
    digest = content_hash(document)
    # Ensure the document renderer (including special annexes) works before locking.
    from .pdf import build_document_pdf
    build_document_pdf(document)
    reset_document(document)
    round = ApprovalRound.objects.create(document=document, roster=roster, content_hash=digest,
        stamp=document.diperbarui_pada.isoformat(), url=url)
    person = actor_row(round, actor)
    event(round, person, actor, 'sign')
    if pending(round):
        queue(round, 'preparing', pending(round))
    else:
        Document.objects.filter(pk=document.pk).update(penyusun_tanggal=timezone.localdate())
        advance(round, 'verifying')
    return round


@transaction.atomic
def act(document_id, actor, round_uid, expected_stamp, decision, note='', effective_date=None,
        allow_previous=None):
    document = Document.objects.select_for_update().get(pk=document_id)
    round = ApprovalRound.objects.select_for_update().defer('final_pdf').filter(
        document_id=document_id, uid=round_uid, state__in=OPEN).first()
    if not round or expected_stamp != round.stamp:
        raise ValidationError('Tahap sudah berubah. Muat ulang halaman.')
    person = actor_row(round, actor)
    if not person or not eligible(document, person, actor):
        raise ValidationError('Anda bukan pejabat yang ditugaskan atau kewenangan telah berubah.')
    current = [p['user_id'] for p in pending(round)]
    if decision == 'return':
        if person['user_id'] not in current and str(actor.pk) != str(document.penyusun_user_id):
            raise ValidationError('Hanya pejabat tahap aktif atau Penyusun utama dapat mengembalikan.')
        if not note.strip() or len(note) > 2000:
            raise ValidationError('Catatan pengembalian wajib (maksimal 2000 karakter).')
        event(round, person, actor, 'return', note.strip())
        reset_document(document)
        set_stamp(round, document)
        advance(round, 'returned')
        return round
    if decision != 'sign' or person['user_id'] not in current:
        raise ValidationError('Anda belum mendapat giliran atau sudah menyelesaikan tahap.')
    if document.diperbarui_pada.isoformat() != round.stamp or content_hash(document) != round.content_hash:
        raise ValidationError('Isi dokumen berubah. Kembalikan dan ajukan ulang; persetujuan lama tidak digunakan.')
    # Persist the existing approval metadata via existing, locked transition helpers.
    from .revision import verify_revision, activate_revision
    if person['role'] == 'verifikator':
        document = verify_revision(document.pk, actor, electronic=True)
    elif person['role'] == 'pengesah':
        if not effective_date:
            raise ValidationError('Tanggal berlaku wajib.')
        if document.revisi_sebelumnya_id and (not allow_previous or not allow_previous(document.revisi_sebelumnya)):
            raise ValidationError('Tidak memiliki izin pengesahan atas revisi sebelumnya.')
        document, _ = activate_revision(document.pk, effective_date, actor=actor, electronic=True)
    event(round, person, actor, 'sign')
    ApprovalMail.objects.filter(round=round, recipient=actor, stage=round.state, state='queued').update(state='skipped')
    set_stamp(round, document)
    if pending(round):
        return round
    if person['role'] == 'penyusun':
        Document.objects.filter(pk=document.pk).update(penyusun_tanggal=timezone.localdate())
        advance(round, 'verifying')
    elif person['role'] == 'verifikator':
        if document.status != 'review':
            raise ValidationError('Seluruh verifikasi belum tercatat.')
        advance(round, 'approving')
    else:
        if document.status != 'active':
            raise ValidationError('Pengesahan belum selesai.')
        advance(round, 'approved')
        # A single final frozen PDF; failure rolls the entire transaction back.
        from .electronic_pdf import final_pdf
        data = final_pdf(document, round)
        round.final_pdf = data
        round.pdf_hash = hashlib.sha256(data).hexdigest()
        round.save(update_fields=['final_pdf','pdf_hash','updated_at'])
    return round


def printable_rows(document, role):
    round = latest(document)
    if not round:
        return None
    if round.state == 'returned':
        from .multi_approval import approval_rows
        return [(name, position, None) for name, position, _ in approval_rows(document, role)]
    signed = {str(e.actor_id): e for e in round.events.filter(action='sign')}
    rows = []
    for person in round.roster:
        if person['role'] == role:
            action = signed.get(person['user_id'])
            rows.append((person['name'], person['position'], timezone.localtime(action.created_at).date() if action else None))
    return rows
