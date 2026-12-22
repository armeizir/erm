"""Additional SMT approval identities; historical records never resolve live holders."""
from datetime import date
from django.core.exceptions import ValidationError
from django.utils import timezone
from .approval_positions import current_positions, holds_position, approval_identity


def name_of(user):
    return user.get_full_name().strip() or user.get_username()


def team(document):
    return document.approval_team or {}


def extra_preparers(document):
    return team(document).get('preparers', [])


def extra_positions(document):
    return team(document).get('positions', [])


def positions(document):
    return [x for x in [document.verifikator_jabatan, *extra_positions(document)] if x]


def build_team(document, primary, primary_position, preparers, additional_positions):
    users = sorted(preparers, key=lambda u: str(u.pk))
    additional_positions = sorted(set(additional_positions))
    if len(users) > 8 or len(additional_positions) > 8:
        raise ValidationError('Maksimal 8 anggota tambahan per peran.')
    if users and not primary:
        raise ValidationError('Pilih penyusun utama terlebih dahulu.')
    if primary and any(u.pk == primary.pk for u in users):
        raise ValidationError('Penyusun utama tidak boleh dipilih kembali sebagai tambahan.')
    if additional_positions and not primary_position:
        raise ValidationError('Pilih jabatan verifikator utama terlebih dahulu.')
    if primary_position in additional_positions:
        raise ValidationError('Jabatan verifikator utama tidak boleh dipilih kembali.')
    previous = {str(row['user_id']): row for row in extra_preparers(document)}
    snapshots = []
    for user in users:
        if str(user.pk) in previous:
            snapshots.append(previous[str(user.pk)])
            continue
        titles = current_positions().filter(user_id=user.pk).order_by('jabatan').values_list('jabatan', flat=True).distinct()
        snapshots.append({'user_id': str(user.pk), 'name': name_of(user),
                          'position': '; '.join(titles), 'date': timezone.localdate().isoformat()})
    return {'preparers': snapshots, 'positions': additional_positions} if snapshots or additional_positions else {}


def current_records(document):
    progress = document.approval_progress or {}
    if document.status not in {'active', 'retired'}:
        if not document.diperbarui_pada or progress.get('stamp') != document.diperbarui_pada.isoformat():
            return []
    return [row for row in progress.get('records', []) if row['position'] in positions(document)]


def all_verified(document):
    return set(positions(document)) == {r['position'] for r in current_records(document)}


def pending_slot(document, actor):
    if not actor or not actor.is_active:
        return None
    records = current_records(document)
    used_users = {r['user_id'] for r in records}
    if str(actor.pk) in used_users:
        return None
    pending = [p for p in positions(document) if p not in {r['position'] for r in records}]
    holders = {}
    for title, uid in current_positions().filter(jabatan__in=pending).values_list('jabatan', 'user_id'):
        if str(uid) not in used_users:
            holders.setdefault(title, set()).add(str(uid))
    actor_id = str(actor.pk)
    candidates = [p for p in pending if actor_id in holders.get(p, set())]

    # Prefer a position that leaves a feasible distinct-person assignment.
    def cover(remaining, unavailable):
        assignments = {}
        def augment(title, seen):
            for uid in sorted(holders.get(title, set()) - unavailable):
                if uid in seen:
                    continue
                seen.add(uid)
                if uid not in assignments or augment(assignments[uid], seen):
                    assignments[uid] = title
                    return True
            return False
        return all(augment(p, set()) for p in remaining)
    return next((p for p in candidates
                 if cover([q for q in pending if q != p], {actor_id})), None)


def can_verify_actor(document, actor):
    if document.status != 'draft':
        return False
    if not extra_positions(document):
        return holds_position(actor, document.verifikator_jabatan)
    return pending_slot(document, actor) is not None


def verify_team(target, actor):
    """Called only under select_for_update in verify_revision."""
    from .models import Document
    slot = pending_slot(target, actor)
    if not slot:
        raise ValidationError('Verifikasi tidak diizinkan: sudah diproses, bukan pemegang jabatan, atau pembagian verifikator berbeda orang belum memungkinkan.')
    records = current_records(target) + [{
        'position': slot, 'user_id': str(actor.pk), 'name': name_of(actor),
        'date': timezone.localdate().isoformat()}]
    complete = set(positions(target)) == {r['position'] for r in records}
    primary = next((r for r in records if r['position'] == target.verifikator_jabatan), None)
    target.verifikator_user_id = primary['user_id'] if primary else None
    target.verifikator_nama = primary['name'] if primary else ''
    target.verifikator_tanggal = timezone.localdate() if complete else None
    target.status = 'review' if complete else 'draft'
    target.approval_progress = {'records': records}
    target.save(update_fields=['status', 'verifikator_user', 'verifikator_nama',
                               'verifikator_tanggal', 'diperbarui_pada', 'approval_progress'])
    target.approval_progress['stamp'] = target.diperbarui_pada.isoformat()
    Document.objects.filter(pk=target.pk).update(approval_progress=target.approval_progress)
    return target


def approval_rows(document, role):
    """Return printable (name, position, process date) rows."""
    name, position = approval_identity(document, role)
    default = [(name, position, getattr(document, role + '_tanggal', None))]
    if role == 'penyusun':
        return default + [(r['name'], r['position'] or '-', date.fromisoformat(r['date']))
                          for r in extra_preparers(document)]
    if role != 'verifikator' or not extra_positions(document):
        return default
    records = {r['position']: r for r in current_records(document)}
    result = []
    for title in positions(document):
        if title in records:
            row = records[title]
            result.append((row['name'], title, date.fromisoformat(row['date'])))
        else:
            names = {}
            if document.status not in {'active', 'retired'}:
                for holder in current_positions().filter(jabatan=title).select_related('user').order_by('user_id'):
                    names[holder.user_id] = name_of(holder.user)
            result.append(('; '.join(names.values()) or '-', title, None))
    return result


def build_unified_team(document, primary, primary_position, preparers, verifier_positions):
    """Translate complete UI selections into the existing additional-member storage."""
    users = list(preparers)
    titles = list(verifier_positions)
    if len(users) > 9 or len(titles) > 9:
        raise ValidationError('Maksimal 9 anggota per peran.')
    if bool(primary) != bool(users) or (primary and not any(u.pk == primary.pk for u in users)):
        raise ValidationError('Penyusun utama harus termasuk dalam daftar penyusun.')
    if bool(primary_position) != bool(titles) or (primary_position and primary_position not in titles):
        raise ValidationError('Verifikator utama harus termasuk dalam daftar jabatan verifikator.')
    return build_team(document, primary, primary_position,
                      [u for u in users if u.pk != primary.pk],
                      [title for title in titles if title != primary_position])
