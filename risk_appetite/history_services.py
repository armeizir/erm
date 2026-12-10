"""Read saved evidence without rebuilding it from today's policy or actuals."""
from types import SimpleNamespace
from django.core.exceptions import PermissionDenied, ValidationError
from .authorization_services import check_actor, digest
from .evaluation_logic import compare_boundary, summarize
from .models import RiskAppetiteSnapshot
from .views import owner_groups
from .workspace_services import consistency_errors


def scoped_snapshots(user):
    check_actor(user, 'view_riskappetitesnapshot')
    query = RiskAppetiteSnapshot.objects.select_related('actor')
    if not user.is_superuser:
        query = query.filter(payload__statement__owner_id__in=list(owner_groups(user).values_list('pk', flat=True)))
    return query


def require_snapshot_access(user, snapshot):
    check_actor(user, 'view_riskappetitesnapshot', [snapshot.payload['statement']['owner_id']])
    for group in snapshot.payload['groups']:
        if group['source_kind'] == 'metric_actual':
            permissions = ('corporate_risk.view_riskmetric', 'corporate_risk.view_montecarlometrichistory')
        elif group['source_kind'] == 'mrr_kri':
            permissions = ('monthly_report.view_monthlyriskreport', 'monthly_report.view_monthlyriskreportitem')
        else:
            raise PermissionDenied
        if not user.has_perms(permissions):
            raise PermissionDenied
        if group['source_kind'] == 'mrr_kri':
            from monthly_report.models import MonthlyRiskReport
            from monthly_report.nas_services import can_access_report
            for row in group['rows']:
                report = MonthlyRiskReport.objects.filter(pk=row.get('lineage', {}).get('report_id')).first()
                if report is None or not can_access_report(user, report):
                    raise PermissionDenied


def frozen_groups(snapshot):
    """Verify digest and recompute classifications solely from frozen operands."""
    if digest(snapshot.payload) != snapshot.digest:
        raise ValidationError('Integritas snapshot gagal; evaluasi diblokir.')
    payload = snapshot.payload
    if payload.get('schema') != 'raf-evaluation-v1' or payload.get('official') is not True:
        raise ValidationError('Schema snapshot resmi tidak didukung.')
    if (payload.get('policy', {}).get('id') != snapshot.version_id or
            payload.get('period') != snapshot.period.isoformat()):
        raise ValidationError('Identitas snapshot tidak konsisten dengan evidence.')
    try:
        return _frozen_groups(payload)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValidationError('Struktur evidence snapshot tidak lengkap atau tidak valid.') from exc


def _frozen_groups(payload):
    boundaries = {b['id']: SimpleNamespace(**b) for b in payload['boundaries']}
    if len(boundaries) != len(payload['boundaries']):
        raise ValueError('Boundary duplicate')
    results = []
    keys = set()
    for group in payload['groups']:
        key = (group['mapping_id'], group['source_kind'])
        if key in keys:
            raise ValueError('Group duplicate')
        keys.add(key)
        selected = [boundaries[r['boundary_id']] for r in group['rows']]
        if any(r['kind'] != boundaries[r['boundary_id']].kind for r in group['rows']):
            raise ValueError('Boundary kind mismatch')
        errors = consistency_errors(selected)
        rows = [{**r, **compare_boundary(boundaries[r['boundary_id']], r.get('observed'))}
                for r in group['rows']]
        summary = summarize(rows)
        if errors:
            summary.update(status='INCOMPLETE', complete=False)
        elif not summary['complete'] and summary['status'] == 'NO DATA' and any(r.get('observed') is not None for r in rows):
            summary['status'] = 'INCOMPLETE'
        results.append({**group, **summary, 'rows': rows, 'boundaries': selected, 'issues': errors})
    return results


def readable_snapshots(user, query=None):
    for snapshot in scoped_snapshots(user) if query is None else query:
        try:
            require_snapshot_access(user, snapshot)
        except PermissionDenied:
            continue
        yield snapshot


def snapshot_trend(user, snapshot):
    require_snapshot_access(user, snapshot)
    current = frozen_groups(snapshot)
    previous = next(readable_snapshots(user, scoped_snapshots(user).filter(
        payload__statement__id=snapshot.payload['statement']['id'], period__lt=snapshot.period
    ).order_by('-period', '-pk')), None)
    old = {(g['mapping_id'], g['source_kind']): g for g in frozen_groups(previous)} if previous else {}
    rows = []
    for group in current:
        prior = old.get((group['mapping_id'], group['source_kind']))
        comparable = bool(prior and [vars(b) for b in prior['boundaries']] == [vars(b) for b in group['boundaries']])
        rows.append({'group': group, 'previous': prior if comparable else None, 'comparable': comparable})
    return {'previous_snapshot': previous, 'rows': rows}
