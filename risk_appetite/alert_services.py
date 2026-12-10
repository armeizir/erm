"""Snapshot-based detection and explicit, append-only in-app follow-up."""
from types import SimpleNamespace
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from risk.ews_services import pairing_for
from .authorization_services import check_actor
from .history_services import scoped_snapshots, require_snapshot_access, frozen_groups
from .models import RiskAppetiteAlert, RiskAppetiteAlertEvent


def scoped_alerts(user):
    check_actor(user, 'view_riskappetitealert')
    return RiskAppetiteAlert.objects.filter(snapshot__in=scoped_snapshots(user)).select_related('snapshot', 'actor').prefetch_related('events__actor')


def alert_state(alert):
    events = list(alert.events.all())
    last = events[-1] if events else None
    due = next((event.due_date for event in reversed(events) if event.due_date), None)
    state = last.action if last else 'open'
    return {'state': state, 'sequence': last.sequence if last else 0, 'due_date': due,
            'overdue': bool(due and due < timezone.localdate() and state != 'closed'), 'events': events}


@transaction.atomic
def detect_alerts(user, snapshot_id):
    check_actor(user, 'add_riskappetitealert')
    snapshot = scoped_snapshots(user).select_for_update().get(pk=snapshot_id)
    require_snapshot_access(user, snapshot)
    alerts = []
    for group in frozen_groups(snapshot):
        if group['status'] == 'NORMAL' and group['complete']:
            continue
        alert, _ = RiskAppetiteAlert.objects.get_or_create(snapshot=snapshot, mapping_id=group['mapping_id'],
            source_kind=group['source_kind'], defaults={'level': group['status'], 'actor': user})
        alerts.append(alert)
    return alerts


@transaction.atomic
def follow_up(user, alert_id, *, action, expected_sequence, note, evidence='', due_date=None):
    check_actor(user, 'close_alert' if action == 'closed' else 'manage_alert')
    alert = scoped_alerts(user).select_for_update().get(pk=alert_id)
    require_snapshot_access(user, alert.snapshot)
    frozen_groups(alert.snapshot)
    current = alert_state(alert)
    if current['sequence'] != expected_sequence:
        raise ValidationError('Tindak lanjut berubah. Muat ulang sebelum menyimpan.')
    transitions = {'open': {'acknowledged'}, 'acknowledged': {'working'},
        'working': {'working', 'submitted'}, 'submitted': {'working', 'closed'},
        'closed': {'reopened'}, 'reopened': {'working'}}
    if action not in transitions[current['state']]:
        raise ValidationError('Urutan tindak lanjut tidak valid.')
    note, evidence = note.strip(), evidence.strip()
    if not note or len(note) > 2000 or len(evidence) > 2000:
        raise ValidationError('Catatan wajib diisi; maksimum 2.000 karakter per field.')
    if action in ('submitted', 'closed') and not evidence:
        raise ValidationError('Evidence wajib untuk pengajuan dan verifikasi penutupan.')
    if due_date and due_date < timezone.localdate():
        raise ValidationError('Tenggat baru tidak boleh di masa lalu.')
    if action == 'closed':
        owner = alert.snapshot.payload['statement']['owner_id']
        pairing = pairing_for(SimpleNamespace(unit_id=owner))
        if pairing != user or current['events'][-1].actor_id == user.pk:
            raise PermissionDenied('Penutupan memerlukan Pairing aktif yang berbeda dari pengaju tindak lanjut.')
    return RiskAppetiteAlertEvent.objects.create(alert=alert, sequence=current['sequence']+1,
        action=action, actor=user, note=note, evidence=evidence, due_date=due_date)
