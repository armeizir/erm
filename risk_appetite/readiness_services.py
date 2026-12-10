"""Read-only deployment evidence. Business readiness is reported separately."""
from importlib import import_module
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from .authorization_services import digest
from .history_services import frozen_groups
from .models import RiskAppetiteSnapshot, RiskAppetitePrediction, RiskAppetiteAlert, RiskAppetiteVersion


def readiness_report():
    checks = {}
    checks['sqlite_engine'] = connection.vendor == 'sqlite'
    executor = MigrationExecutor(connection)
    checks['migrations_applied'] = not executor.migration_plan(executor.loader.graph.leaf_nodes())
    missing = []
    if connection.vendor == 'sqlite':
        expected = set()
        for module, method in [('0002_policy_guards', 'triggers'), ('0003_explicit_binding', 'clauses'),
                               ('0005_immutable_evidence_guards', 'clauses')]:
            expected.update(name for name, _ in getattr(import_module('risk_appetite.migrations.'+module), method)())
        expected.update(import_module('risk_appetite.migrations.0007_monitoring').guard_names())
        expected.update(['raf_prediction_update', 'raf_prediction_delete'])
        with connection.cursor() as cursor:
            cursor.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
            missing = sorted(expected - {r[0] for r in cursor.fetchall()})
            cursor.execute('PRAGMA integrity_check')
            checks['database_integrity'] = cursor.fetchall() == [('ok',)]
            cursor.execute('PRAGMA foreign_key_check')
            checks['foreign_keys'] = not cursor.fetchall()
        checks['evidence_guards'] = not missing
    if checks['migrations_applied']:
        bad_snapshots, bad_predictions = [], []
        for snapshot in RiskAppetiteSnapshot.objects.iterator():
            try:
                frozen_groups(snapshot)
            except Exception as exc:
                from django.core.exceptions import ValidationError
                if not isinstance(exc, (ValidationError, ValueError, KeyError, TypeError)):
                    raise
                bad_snapshots.append(snapshot.pk)
        for result in RiskAppetitePrediction.objects.select_related('snapshot').iterator():
            if digest(result.payload) != result.digest or result.payload.get('snapshot_digest') != result.snapshot.digest:
                bad_predictions.append(result.pk)
        checks['snapshot_integrity'] = not bad_snapshots
        checks['prediction_integrity'] = not bad_predictions
        counts = {'effective_versions': RiskAppetiteVersion.objects.filter(status='Effective').count(),
            'snapshots': RiskAppetiteSnapshot.objects.count(), 'alerts': RiskAppetiteAlert.objects.count(),
            'predictions': RiskAppetitePrediction.objects.count()}
    else:
        bad_snapshots, bad_predictions, counts = [], [], {}
    return {'technical_ready': all(checks.values()), 'checks': checks, 'missing_guards': missing,
        'invalid_snapshot_ids': bad_snapshots, 'invalid_prediction_ids': bad_predictions,
        'business_evidence_counts': counts, 'notifications': 'RAF in-app only; no delivery queue',
        'business_readiness': 'Memerlukan kebijakan/boundary sah, sumber verified/approved dan UAT pejabat berwenang.',
        'deployment': 'Tidak dijalankan; readiness teknis bukan persetujuan go-live.'}
