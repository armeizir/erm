"""Executive RAF summaries use explicit periods and never substitute legacy targets."""
from collections import Counter
from datetime import date
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone
from .history_services import scoped_snapshots, require_snapshot_access, frozen_groups
from .evaluation_services import evaluation_period
from .authorization_services import digest
from .views import versions


def dashboard_period(value=None, year=None):
    start, _ = evaluation_period(value, timezone.localdate())
    if value is None and year and start.year != year:
        start = date(year, 12, 1)
    if year and start.year != year:
        raise ValueError('Periode RAF harus sesuai tahun dashboard.')
    return start


def risk_summary(user, risk, period):
    summary = {'status': 'NO DATA', 'complete': False, 'period': period, 'rows': [],
               'counts': {}, 'open_alerts': None, 'reason': 'Snapshot resmi periode ini belum tersedia.'}
    if not risk or not user.is_active or not getattr(user, 'is_staff', False) or not user.has_perm('risk_appetite.view_riskappetitesnapshot'):
        summary['reason'] = 'Snapshot RAF belum tersedia atau izin baca belum diberikan.'
        return summary
    expected = set(versions(user).filter(mappings__risk=risk, year=period.year,
        start__lte=period, end__gte=period).exclude(status__in=['Draft', 'Withdrawn']).values_list('statement_id', flat=True))
    covered, denied, alert_ids = set(), False, []
    snapshots = scoped_snapshots(user).filter(period=period).order_by('pk')
    for snapshot in snapshots:
        if not any(g['risk_id'] == risk.pk for g in snapshot.payload['groups']):
            continue
        try:
            require_snapshot_access(user, snapshot)
        except PermissionDenied:
            denied = True
            continue
        try:
            groups = frozen_groups(snapshot)
        except ValidationError:
            denied = True
            continue
        covered.add(snapshot.payload['statement']['id'])
        for group in groups:
            if group['risk_id'] != risk.pk:
                continue
            predictive = None
            if user.has_perm('risk_appetite.view_riskappetiteprediction'):
                from .predictive_services import require_prediction_access
                saved = snapshot.predictions.filter(payload__mapping_id=group['mapping_id'],
                    payload__source_kind=group['source_kind']).order_by('-pk').first()
                if saved:
                    try:
                        require_prediction_access(user, saved)
                    except PermissionDenied:
                        pass
                    else:
                        if digest(saved.payload) == saved.digest and saved.payload.get('snapshot_digest') == snapshot.digest:
                            predictive = saved
            summary['rows'].append({'snapshot': snapshot, 'group': group, 'predictive': predictive})
            alert_ids.extend(snapshot.alerts.filter(mapping_id=group['mapping_id'],
                source_kind=group['source_kind']).values_list('pk', flat=True))
    counts = Counter(row['group']['status'] for row in summary['rows'])
    complete = bool(summary['rows']) and all(row['group']['complete'] for row in summary['rows']) and not (expected - covered) and not denied
    status = ('BREACH' if counts['BREACH'] else 'WARNING' if counts['WARNING'] else
              'NORMAL' if complete else 'INCOMPLETE' if summary['rows'] or denied else 'NO DATA')
    summary.update(status=status, complete=complete, counts=dict(counts),
        reason='Snapshot resmi lengkap.' if complete else 'Cakupan snapshot, integritas, atau izin sumber belum lengkap.')
    if user.has_perm('risk_appetite.view_riskappetitealert'):
        from .models import RiskAppetiteAlert
        from .alert_services import alert_state
        summary['open_alerts'] = sum(alert_state(a)['state'] != 'closed' for a in
            RiskAppetiteAlert.objects.filter(pk__in=alert_ids).prefetch_related('events'))
    return summary
