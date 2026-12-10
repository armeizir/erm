"""RAF 2A: read-only, explicitly scoped mapping inventory. No breach evaluation."""
from collections import defaultdict
from datetime import date
import calendar

from corporate_risk.models import MonteCarloMetricHistory, RiskMetric
from monthly_report.models import MonthlyRiskReport, MonthlyRiskReportItem
from monthly_report.nas_services import can_access_report
from risk.models import ProfilRisikoKorporatItem, ProfilRisikoKorporatSumber
from .models import RiskAppetiteMapping


def month_window(value, today):
    """Strict calendar month; never silently replace malformed/future input."""
    if value is None:
        return today.replace(day=1), today
    if len(value) != 7 or value[4] != '-' or not (value[:4]+value[5:]).isascii() or not (value[:4]+value[5:]).isdigit():
        raise ValueError('Gunakan periode YYYY-MM.')
    start = date(int(value[:4]), int(value[5:]), 1)
    if start > today:
        raise ValueError('Periode masa depan belum dapat dipantau.')
    return start, min(today, start.replace(day=calendar.monthrange(start.year, start.month)[1]))


def period_end(start):
    return start.replace(day=calendar.monthrange(start.year, start.month)[1])


def select_latest(rows):
    """Select one latest revision, not an arbitrary row among equal revisions."""
    if not rows:
        return None, 'Belum ada laporan'
    newest = max(row.versi for row in rows)
    candidates = [row for row in rows if row.versi == newest]
    if len(candidates) != 1:
        return None, 'Ambigu: revisi tertinggi ganda'
    report = candidates[0]
    if report.status not in ('approved', 'locked'):
        return None, 'Revisi terbaru belum approved/locked'
    return report, ''


def unit_text(value):
    # No unit conversion or alias guessing. Case can distinguish physical units.
    return (value or '').strip()


def boundary_candidates(boundaries, unit, direction):
    """Potential compatibility only; never an approved boundary association."""
    return [b.kind for b in boundaries if b.measure == 'Operasional'
            and unit_text(unit) and unit_text(b.unit) == unit_text(unit)
            and direction and b.direction == direction
            and (b.horizon or '').strip().casefold() == 'bulanan']


def mrr_preview(user, source, start, cutoff):
    if not user.has_perms(('monthly_report.view_monthlyriskreport', 'monthly_report.view_monthlyriskreportitem')):
        return {'status': 'Izin baca MRR diperlukan'}
    item = source.reassessment_item
    if not item.key_risk_indicators or not item.key_risk_indicators.strip():
        return {'status': 'Definisi KRI belum diisi'}
    if (not item.is_active or (item.valid_from and item.valid_from > cutoff)
            or (item.valid_to and item.valid_to < start)):
        return {'status': 'Item sumber tidak aktif / di luar masa berlaku'}
    reports = list(MonthlyRiskReport.objects.filter(
        reassessment_id=item.summary_id, tahun_buku__tahun=start.year,
        periode__jenis_periode='bulanan', periode__tanggal_mulai=start,
        periode__tanggal_selesai=period_end(start)).select_related('reassessment'))
    report, reason = select_latest(reports)
    if report is None:
        return {'status': reason}
    if not can_access_report(user, report):
        return {'status': 'Izin objek MRR diperlukan'}
    rows = list(MonthlyRiskReportItem.objects.filter(report=report, risk_event_id=item.pk)[:2])
    if len(rows) != 1:
        return {'status': 'Baris KRI tidak ada / ambigu', 'reference': f'MRR #{report.pk} v{report.versi}'}
    row = rows[0]
    text = (row.realisasi_kri_text or '').strip()
    value = row.realisasi_nilai_kri
    result = {'reference': f'MRR #{report.pk} v{report.versi} / item #{row.pk}',
              'status': 'Sumber approved/locked (bukan evaluasi RAS)',
              'lineage': {'model': 'monthly_report.MonthlyRiskReportItem', 'id': row.pk,
                  'report_id': report.pk, 'report_version': report.versi, 'report_status': report.status,
                  'reassessment_id': item.summary_id,
                  'source_id': getattr(source, 'pk', None), 'risk_event_id': item.pk, 'provider_id': item.unit_bisnis_id,
                  'period_id': report.periode_id, 'period_start': start, 'period_end': period_end(start),
                  'value': value, 'text': text}}
    if value is not None and text:
        result['status'] = 'Ambigu: angka dan teks sama-sama terisi'
    elif value is not None:
        result['value'] = value
    elif text:
        result['text'] = text
        result['status'] = 'KRI teks/komposit; tidak dievaluasi numerik'
    else:
        result['status'] = 'Realisasi KRI kosong'
    return result


def metric_preview(user, metric, start, cutoff):
    if not user.has_perms(('corporate_risk.view_riskmetric', 'corporate_risk.view_montecarlometrichistory')):
        return {'status': 'Izin baca histori metrik diperlukan'}
    rows = list(MonteCarloMetricHistory.objects.filter(
        metric=metric, periode__jenis_periode='bulanan', periode__tanggal_mulai=start,
        periode__tanggal_selesai=period_end(start), tanggal_data__gte=start,
        tanggal_data__lte=cutoff)[:2])
    if len(rows) != 1:
        return {'status': 'Histori periode tidak ada / ambigu'}
    row = rows[0]
    if row.status != MonteCarloMetricHistory.STATUS_VERIFIED:
        return {'status': 'Histori belum terverifikasi', 'reference': f'Histori #{row.pk}'}
    return {'status': 'Histori aktual terverifikasi (bukan probabilitas Monte Carlo)',
            'reference': f'Histori #{row.pk} / {row.tanggal_data:%Y-%m-%d}', 'value': row.metric_value,
            'lineage': {'model': 'corporate_risk.MonteCarloMetricHistory', 'id': row.pk,
                'metric_id': metric.pk, 'metric_name': metric.name, 'unit': metric.unit, 'direction': metric.direction,
                'period_id': row.periode_id, 'period_start': start, 'period_end': period_end(start),
                'data_date': row.tanggal_data, 'status': row.status, 'value': row.metric_value}}


def mapping_inventory(user, versions, groups, start, cutoff):
    risks = ProfilRisikoKorporatItem.objects.filter(summary__tahun=start.year).select_related('summary')
    if not user.is_superuser:
        risks = risks.filter(relasi_unit__unit_bisnis__in=groups).distinct()
    risks = list(risks.order_by('summary_id', 'no_item', 'pk'))
    ids = [risk.pk for risk in risks]
    owner_links = defaultdict(set)
    for rid, gid in ProfilRisikoKorporatItem.objects.filter(pk__in=ids, relasi_unit__unit_bisnis__in=groups).values_list('pk', 'relasi_unit__unit_bisnis_id'):
        owner_links[rid].add(gid)
    metrics = defaultdict(list)
    for metric in RiskMetric.objects.filter(corporate_risk_item_id__in=ids, is_active=True).order_by('pk'):
        metrics[metric.corporate_risk_item_id].append(metric)
    sources = defaultdict(list)
    for source in ProfilRisikoKorporatSumber.objects.filter(risiko_korporat_id__in=ids, reassessment_item__unit_bisnis__in=groups,
            reassessment_item__summary__tahun=start.year, reassessment_item__summary__unit_bisnis__in=groups, reassessment_item__is_active=True).select_related('reassessment_item').order_by('pk'):
        sources[source.risiko_korporat_id].append(source)
    # Versions are already access-filtered. Only current effective rows count as approved coverage;
    # historical month is a source preview, not a reconstruction of historical approval state.
    mapped = defaultdict(list)
    for mapping in RiskAppetiteMapping.objects.filter(version__in=versions, version__year=start.year,
            risk_id__in=ids).select_related('version__statement', 'metric', 'kri__reassessment_item__summary').prefetch_related('version__boundaries').order_by('version_id', 'pk'):
        mapped[mapping.risk_id].append(mapping)
    result = []
    for risk in risks:
        entries = []
        seen = set()
        for mapping in mapped[risk.pk]:
            version = mapping.version
            owner = version.statement.owner_id
            effective = version.status == 'Effective' and version.start <= cutoff <= version.end
            row = {'version': version, 'effective': effective, 'issues': []}
            key = (version.pk, mapping.metric_id, mapping.kri_id)
            if key in seen:
                row['issues'].append('Mapping identik ganda; perlu rekonsiliasi draf/revisi')
            seen.add(key)
            if owner not in owner_links[risk.pk]:
                row['issues'].append('Relasi risk owner tidak lagi berlaku')
                entries.append(row)
                continue
            bounds = list(version.boundaries.all())
            if mapping.metric_id:
                metric = mapping.metric
                if metric.corporate_risk_item_id != risk.pk or not metric.is_active:
                    row['issues'].append('Metrik tidak aktif / tidak sesuai risiko')
                else:
                    row['metric'] = metric
                    row['metric_candidates'] = boundary_candidates(bounds, metric.unit, {'increase':'Naik','decrease':'Turun'}.get(metric.direction))
                    row['metric_preview'] = metric_preview(user, metric, start, cutoff)
                    if not row['metric_candidates']:
                        row['issues'].append('Belum ada kandidat boundary operasional bulanan dengan satuan dan arah sama untuk metrik')
            if mapping.kri_id:
                source = mapping.kri
                item = source.reassessment_item
                from .authorization_services import cross_unit_authorization
                from django.core.exceptions import ValidationError
                authorized = True
                try:
                    cross_unit_authorization(version, source, start, cutoff)
                except ValidationError:
                    authorized = False
                if (source.risiko_korporat_id != risk.pk or not authorized
                        or item.unit_bisnis_id != item.summary.unit_bisnis_id or item.summary.tahun != start.year):
                    row['issues'].append('Sumber KRI tidak sesuai risiko, unit atau tahun')
                else:
                    row['source'] = source
                    row['kri_candidates'] = boundary_candidates(bounds, item.unit_satuan_kri,
                        {'lower_better':'Naik','higher_better':'Turun'}.get(item.kri_threshold_direction))
                    row['kri_preview'] = mrr_preview(user, source, start, cutoff)
                    if not row['kri_candidates']:
                        row['issues'].append('Belum ada kandidat boundary operasional bulanan dengan satuan dan arah sama untuk KRI')
            if not mapping.metric_id and not mapping.kri_id:
                row['issues'].append('Mapping risiko saja; belum ada sumber pemantauan')
            entries.append(row)
        result.append({'risk': risk, 'metric_count': len(metrics[risk.pk]),
                       'source_count': len(sources[risk.pk]), 'entries': entries,
                       'mapped': bool(entries), 'effective': any(r['effective'] and 'Relasi risk owner tidak lagi berlaku' not in r['issues'] for r in entries),
                       'has_source': any(r.get('metric') or r.get('source') for r in entries)})
    return {'rows': result, 'total': len(result), 'mapped_count': sum(r['mapped'] for r in result),
            'effective_count': sum(r['effective'] for r in result), 'source_count': sum(r['has_source'] for r in result)}
