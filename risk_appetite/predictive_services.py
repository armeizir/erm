"""Explicit predictive scenarios against frozen RAF boundaries, never approvals."""
from datetime import date
from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from .authorization_services import check_actor, digest, json_data
from .evaluation_logic import compare_boundary, summarize, decimal_value
from .history_services import require_snapshot_access, frozen_groups, scoped_snapshots
from .mapping_services import period_end, metric_preview
from .models import RiskAppetitePrediction


def shift_month(start, months):
    index = start.year * 12 + start.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, 1)


def compare_projection(boundaries, observed, samples=None):
    rows = []
    draws = [decimal_value(v) for v in samples] if samples else None
    for boundary in boundaries:
        result = compare_boundary(boundary, observed)
        probability = None
        if draws:
            violations = sum(compare_boundary(boundary, value)['status'] in ('WARNING', 'BREACH') for value in draws)
            probability = Decimal(100) * violations / len(draws)
        rows.append({'kind': boundary.kind, 'boundary_id': boundary.id, **result,
                     'probability_breach_pct': probability, 'sample_count': len(draws) if draws else None})
    return {'rows': rows, **summarize(rows)}


@transaction.atomic
def prediction(user, snapshot, *, mapping_id, source_kind, mode, horizon, rationale,
               forecast_id=None, result_id=None, observed=None, trials=1000, seed=42):
    check_actor(user, 'view_riskappetiteprediction')
    require_snapshot_access(user, snapshot)
    if not rationale.strip() or len(rationale) > 2000:
        raise ValidationError('Alasan dan asumsi analisis wajib diisi (maksimum 2.000 karakter).')
    groups = [g for g in frozen_groups(snapshot) if g['mapping_id'] == mapping_id and g['source_kind'] == source_kind]
    if len(groups) != 1 or not groups[0]['complete']:
        raise ValidationError('Mapping snapshot tidak lengkap atau tidak unik.')
    group = groups[0]
    bounds = group['boundaries']
    if any(b.measure != 'Operasional' or b.horizon.strip().casefold() != 'bulanan' for b in bounds):
        raise ValidationError('Analisis memerlukan boundary operasional bulanan yang kompatibel.')
    months = (horizon.year-snapshot.period.year)*12 + horizon.month-snapshot.period.month
    if horizon.day != 1 or not 1 <= months <= 12 or period_end(horizon) > date.fromisoformat(snapshot.payload['policy']['end']):
        raise ValidationError('Horizon harus 1–12 bulan setelah snapshot dan dicakup periode kebijakan yang dibekukan.')
    rows, sources, assumptions = [], [], []
    metric = None
    if mode != 'stress':
        if source_kind != 'metric_actual':
            raise ValidationError('Forecast/Monte Carlo memerlukan Risk Metric. Gunakan stress test eksplisit untuk KRI.')
        from corporate_risk.models import RiskMetric
        mappings = [m for m in snapshot.payload['mappings'] if m['id'] == mapping_id]
        metric = RiskMetric.objects.filter(pk=mappings[0]['metric_id'], is_active=True,
            corporate_risk_item_id=group['risk_id']).first()
        if not metric or metric.unit.strip() != bounds[0].unit.strip() or {
                'increase': 'Naik', 'decrease': 'Turun'}.get(metric.direction) != bounds[0].direction:
            raise ValidationError('Definisi/satuan/arah Risk Metric berubah atau tidak aktif.')
    if mode == 'stress':
        value = decimal_value(observed)
        rows.append({'period': horizon, 'value': value, **compare_projection(bounds, value)})
        assumptions.append('Nilai input pengguna adalah hipotetis, bukan aktual atau probabilitas.')
    elif mode == 'forecast':
        if not user.has_perm('risk.view_riskforecastresult'):
            raise PermissionDenied
        from risk.models import RiskForecastResult
        source = RiskForecastResult.objects.filter(pk=forecast_id, risk_metric=metric,
            period_start=horizon, period_end=period_end(horizon), forecast_date__lte=timezone.localdate()).first()
        if not source or source.forecast_date >= horizon:
            raise ValidationError('Forecast harus memiliki sumber dan horizon bulanan yang tepat serta dibuat sebelum horizon.')
        value = decimal_value(source.forecast_value)
        sources.append({'model': 'risk.RiskForecastResult', **json_data(RiskForecastResult.objects.filter(pk=source.pk).values().get())})
        rows.append({'period': horizon, 'value': value, **compare_projection(bounds, value)})
        assumptions.append('Forecast tersimpan; confidence/scenario mengikuti sumber. Probabilitas breach tidak diturunkan dari satu nilai forecast.')
    elif mode == 'saved_mc':
        if not user.has_perm('corporate_risk.view_multimetricmontecarloresult'):
            raise PermissionDenied
        from corporate_risk.models import MultiMetricMonteCarloResult
        result = MultiMetricMonteCarloResult.objects.filter(pk=result_id, corporate_risk_item_id=group['risk_id']).select_related('forecast_periode').first()
        if not result or result.forecast_periode.tanggal_selesai > period_end(snapshot.period):
            raise ValidationError('Hasil Monte Carlo tidak sesuai risiko atau cutoff snapshot.')
        matches = [m for m in (result.metric_snapshot or {}).get('metrics', []) if m.get('metric_id') == metric.pk]
        if len(matches) != 1 or matches[0].get('unit') != bounds[0].unit or matches[0].get('direction') != metric.direction:
            raise ValidationError('Hasil Monte Carlo tidak mempunyai definisi metric yang cocok dan unik.')
        mr = matches[0]
        history = mr.get('history_rows', [])
        last_date = max((date.fromisoformat(h['tanggal']) for h in history if h.get('tanggal')), default=None)
        if last_date is None or last_date > period_end(snapshot.period):
            raise ValidationError('Lineage tanggal histori Monte Carlo belum valid.')
        projections = []
        for row in mr.get('projection_rows', []):
            when = date.fromisoformat(row['forecast_date']).replace(day=1) if row.get('forecast_date') else shift_month(last_date, int(row['bulan_index']))
            if when == horizon:
                projections.append(row)
        if len(projections) != 1:
            raise ValidationError('Proyeksi bulanan untuk horizon tidak ada atau ambigu; total tahunan tidak dipakai.')
        projected = projections[0]
        value = decimal_value(projected.get('p50'))
        rows.append({'period': horizon, 'value': value, 'p20': projected.get('p20'), 'p80': projected.get('p80'),
                     **compare_projection(bounds, value)})
        sources.append({'model': 'corporate_risk.MultiMetricMonteCarloResult', 'id': result.pk,
            'updated_at': result.updated_at, 'metric': mr, 'simulation': result.simulation_snapshot,
            'fingerprint': digest({'metric': result.metric_snapshot, 'simulation': result.simulation_snapshot})})
        assumptions.append('P50/P20/P80 bulanan dari hasil existing. Sampel mentah tidak tersimpan; probabilitas breach tidak tersedia. Status verifikasi histori mengikuti evidence sumber existing.')
    elif mode == 'monte_carlo':
        if not user.has_perm('corporate_risk.view_multimetricmontecarloresult'):
            raise PermissionDenied
        if isinstance(trials, bool) or not isinstance(trials, int) or not 1000 <= trials <= 10000 or not isinstance(seed, int) or not 0 <= seed <= 2147483647:
            raise ValidationError('Trials harus 1.000–10.000 dan seed harus 0–2.147.483.647.')
        histories = []
        for offset in (-2, -1, 0):
            month = shift_month(snapshot.period, offset)
            item = metric_preview(user, metric, month, period_end(month))
            if 'value' not in item:
                raise ValidationError('Monte Carlo membutuhkan tiga bulan berurutan, unik, dan verified: ' + item['status'])
            value = decimal_value(item['value'])
            if value < 0:
                raise ValidationError('Model Normal terpotong existing hanya mendukung histori nonnegatif.')
            histories.append(value)
            sources.append(item['lineage'])
        if histories[-1] != decimal_value(group['rows'][0]['observed']):
            raise ValidationError('Aktual baseline berubah setelah snapshot. Gunakan evidence yang konsisten.')
        from corporate_risk.services import _simulate_metric, percentile
        simulation = _simulate_metric([float(v) for v in histories], months_ahead=months,
            n_simulations=trials, distribution_type='normal', rng_seed=seed, capture_monthly_draws=True)
        for index, draws in enumerate(simulation['raf_monthly_draws'], start=1):
            value = decimal_value(percentile(draws, .5))
            rows.append({'period': shift_month(snapshot.period, index), 'value': value,
                'p05': percentile(draws, .05), 'p95': percentile(draws, .95),
                'draws_digest': digest(draws), **compare_projection(bounds, value, draws)})
        assumptions.extend(['Model existing: rolling SMA-3, Normal terpotong di nol; inovasi bulanan independen.',
            'Sigma = max(abs(SMA-3 − P15 histori), 0.0001). Ini asumsi model, bukan probabilitas kebijakan yang disahkan.',
            'Probabilitas breach adalah frekuensi sampel yang melanggar operator boundary per bulan; P05/P95 adalah interval simulasi.',
            'Tiga observasi adalah minimum teknis. Histori verified dibaca saat analisis; hasil bukan rekonstruksi pengetahuan historis.'])
    else:
        raise ValidationError('Metode predictive tidak dikenal.')
    return json_data({'schema': 'raf-prediction-v1', 'official': False, 'snapshot_id': snapshot.pk,
        'snapshot_digest': snapshot.digest, 'engine': 'raf-predictive-v1', 'generated_at': timezone.now(),
        'mapping_id': mapping_id, 'source_kind': source_kind, 'mode': mode, 'horizon': horizon,
        'rationale': rationale.strip(), 'boundaries': [vars(b) for b in bounds], 'sources': sources,
        'trials': trials if mode == 'monte_carlo' else None, 'seed': seed if mode == 'monte_carlo' else None,
        'assumptions': assumptions, 'rows': rows,
        'first_warning_period': next((r['period'] for r in rows if r['status'] in ('WARNING', 'BREACH')), None)})


@transaction.atomic
def save_prediction(user, snapshot, **inputs):
    check_actor(user, 'add_riskappetiteprediction')
    payload = prediction(user, snapshot, **inputs)
    return RiskAppetitePrediction.objects.create(snapshot=snapshot, actor=user, payload=payload, digest=digest(payload))


def require_prediction_access(user, result):
    check_actor(user, 'view_riskappetiteprediction')
    require_snapshot_access(user, result.snapshot)
    mode = result.payload['mode']
    if mode == 'forecast' and not user.has_perm('risk.view_riskforecastresult'):
        raise PermissionDenied
    if mode in ('saved_mc', 'monte_carlo') and not user.has_perm('corporate_risk.view_multimetricmontecarloresult'):
        raise PermissionDenied
