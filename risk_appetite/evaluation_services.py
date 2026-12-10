"""RAF 3A: live read-only preview of closed months, not historical snapshots."""
from collections import defaultdict, Counter
from datetime import timedelta
from django.core.exceptions import ValidationError
from django.utils import timezone
from risk.models import ProfilRisikoKorporatItem
from .binding_services import binding_rows, validate_binding
from .mapping_services import month_window, period_end, metric_preview, mrr_preview
from .evaluation_logic import compare_boundary, summarize


def evaluation_period(value, today):
    if value is None:
        value = (today.replace(day=1)-timedelta(days=1)).strftime('%Y-%m')
    start, cutoff = month_window(value, today)
    return start, cutoff


def policy_ready(version, start, cutoff):
    # Current status only. Do not reconstruct superseded versions from mutable source data.
    if version.status != 'Effective' or version.year != start.year or not (version.start <= start and version.end >= cutoff):
        return False
    from .authorization_services import policy_authorization, document_fingerprint
    try:
        policy_authorization(version, start, cutoff, historical=True, strict=True)
    except ValidationError:
        return False
    events = list(version.events.filter(action='Effective')[:2])
    return (len(events) == 1 and timezone.localtime(events[0].created).date() <= cutoff
            and events[0].snapshot.get('document_fingerprint') == document_fingerprint(version.document))


def evaluate_source(user, mapping, source_kind, bindings, start, cutoff, *, historical=False):
    rows = []
    preview = None
    kind_counts = Counter(binding.boundary.kind for binding in bindings)
    for binding in bindings:
        b = binding.boundary
        row = {'kind': b.kind, 'boundary': b, 'binding_id': binding.pk}
        if kind_counts[b.kind] > 1:
            rows.append({**row, 'status':'INVALID', 'reason':'Jenis batas ganda untuk sumber yang sama'})
            continue
        try:
            validate_binding(binding, start=start, cutoff=cutoff, historical=historical)
        except ValidationError as exc:
            rows.append({**row, 'status':'INVALID', 'reason': '; '.join(exc.messages)})
            continue
        if preview is None:
            if source_kind == 'metric_actual':
                preview = metric_preview(user, mapping.metric, start, cutoff)
            elif source_kind == 'mrr_kri':
                item = mapping.kri.reassessment_item
                if (item.valid_from and item.valid_from > start) or (item.valid_to and item.valid_to < cutoff):
                    preview = {'status':'Masa berlaku KRI tidak mencakup satu bulan penuh'}
                else:
                    preview = mrr_preview(user, mapping.kri, start, cutoff)
            else:
                preview = {'status':'Jenis sumber tidak didukung'}
        result = compare_boundary(b, preview.get('value'))
        if result['status'] == 'NO DATA' and 'value' not in preview:
            result['reason'] = preview['status']
        rows.append({**row, **result, 'reference':preview.get('reference', ''), 'lineage':preview.get('lineage', {})})
    if len(bindings) == 4 and len(kind_counts) == 4:
        from .workspace_services import consistency_errors
        errors = consistency_errors([b.boundary for b in bindings])
        if errors:
            for row in rows:
                row.update(status='INVALID', reason='; '.join(errors))
    summary = summarize(rows)
    return {'mapping_id':mapping.pk, 'source_kind':source_kind, 'rows':rows, **summary}


def evaluation_inventory(user, versions, groups, start, cutoff):
    risks = ProfilRisikoKorporatItem.objects.filter(summary__tahun=start.year).select_related('summary')
    if not user.is_superuser:
        risks = risks.filter(relasi_unit__unit_bisnis__in=groups).distinct()
    risks = list(risks.order_by('summary_id', 'no_item', 'pk'))
    risk_ids = {risk.pk for risk in risks}
    entries = defaultdict(list)
    closed = cutoff == period_end(start) and cutoff < timezone.localdate()
    if closed:
        candidates = versions.filter(status='Effective', year=start.year, start__lte=start, end__gte=cutoff).order_by('statement_id','pk')
        for version in candidates:
            if not policy_ready(version, start, cutoff):
                continue
            grouped = defaultdict(list)
            for binding in binding_rows(version):
                grouped[binding.mapping_id, binding.source_kind].append(binding)
            for mapping in version.mappings.filter(risk_id__in=risk_ids).select_related('metric','kri__reassessment_item__summary','risk__summary'):
                source_kinds = set(kind for mid, kind in grouped if mid == mapping.pk)
                if mapping.metric_id:
                    source_kinds.add('metric_actual')
                if mapping.kri_id:
                    source_kinds.add('mrr_kri')
                if not source_kinds:
                    source_kinds.add('unbound')
                for kind in sorted(source_kinds):
                    group = evaluate_source(user, mapping, kind, grouped[mapping.pk, kind], start, cutoff, historical=True)
                    entries[mapping.risk_id].append({'version':version, **group})
    result = []
    for risk in risks:
        groups_for_risk = entries[risk.pk]
        complete = bool(groups_for_risk) and all(g['complete'] for g in groups_for_risk)
        statuses = {g['status'] for g in groups_for_risk}
        status = 'BREACH' if 'BREACH' in statuses else ('NO DATA' if not complete else ('WARNING' if 'WARNING' in statuses else 'NORMAL'))
        result.append({'risk':risk, 'groups':groups_for_risk, 'status':status, 'complete':complete})
    counts = Counter(row['status'] for row in result)
    return {'rows':result, 'total':len(result), 'complete_count':sum(row['complete'] for row in result),
            'normal_count':counts['NORMAL'], 'warning_count':counts['WARNING'], 'breach_count':counts['BREACH'],
            'no_data_count':counts['NO DATA'], 'closed':closed}
