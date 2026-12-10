"""RAF 3A4 / 3B: explicit scenarios and immutable official monthly evidence."""
from collections import defaultdict
from copy import copy
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .authorization_services import check_actor, policy_authorization, cross_unit_authorization, json_data, digest
from .binding_services import binding_rows, validate_binding
from .evaluation_logic import KINDS, decimal_value, compare_boundary, summarize
from .evaluation_services import evaluate_source, policy_ready
from .mapping_services import period_end
from .models import RiskAppetiteVersion, RiskAppetiteSnapshot


def consistency_errors(boundaries):
    rows = list(boundaries)
    if len(rows) != 4 or {b.kind for b in rows} != set(KINDS):
        return ['Sumber harus memiliki tepat satu Capacity, Appetite, Tolerance, dan Limit.']
    if len({(b.measure, b.unit.strip(), b.horizon.strip().casefold(), b.direction) for b in rows}) != 1:
        return ['Satuan, pengukuran, horizon, dan arah empat batas harus sama.']
    try:
        by_kind = {b.kind: decimal_value(b.value) for b in rows}
    except ValueError as exc:
        return [str(exc)]
    direction = rows[0].direction
    allowed = ('<', '<=') if direction == 'Naik' else ('>', '>=')
    if direction not in ('Naik', 'Turun') or any(b.operator not in allowed for b in rows):
        return ['Operator harus konsisten dengan arah risiko pada empat batas.']
    values = [by_kind[k] for k in KINDS]
    if direction == 'Turun':
        values = [-v for v in values]
    if values != sorted(values):
        return ['Urutan batas tidak konsisten: Appetite → Tolerance → Limit → Capacity sesuai arah risiko.']
    # With equal thresholds, stricter acceptance must be the inner boundary.
    strict = '<' if direction == 'Naik' else '>'
    ops = {b.kind: b.operator for b in rows}
    if any(values[i] == values[i+1] and ops[KINDS[i]] != strict and ops[KINDS[i+1]] == strict for i in range(3)):
        return ['Operator pada batas yang sama menghasilkan cakupan tidak konsisten.']
    return []


def version_preview(user, version, start, cutoff):
    check_actor(user, 'view_riskappetiteversion', [version.statement.owner_id])
    issues = []
    if version.year != start.year or not version.start <= start <= cutoff <= version.end:
        issues.append('Periode tidak dicakup oleh versi RAS.')
    try:
        policy_authorization(version, start, cutoff, strict=True)
    except ValidationError as exc:
        issues.extend(exc.messages)
    grouped = defaultdict(list)
    for binding in binding_rows(version):
        grouped[binding.mapping_id, binding.source_kind].append(binding)
    groups = []
    for mapping in version.mappings.select_related('risk__summary', 'metric', 'kri__reassessment_item__summary'):
        risk = mapping.risk
        if not risk.kategori_risiko_id or not risk.kategori_risiko.aktif or risk.kategori_risiko_id != version.category_id:
            issues.append(f'Risiko #{risk.pk}: kategori aktif harus sesuai kategori RAS.')
        if not risk.taksonomi_t3_id or not risk.taksonomi_t3.aktif:
            issues.append(f'Risiko #{risk.pk}: taksonomi T3 aktif belum direkonsiliasi.')
        kinds = (['metric_actual'] if mapping.metric_id else []) + (['mrr_kri'] if mapping.kri_id else [])
        if not kinds:
            issues.append(f'Mapping #{mapping.pk} belum memiliki sumber indikator.')
        for kind in kinds:
            bindings = grouped[mapping.pk, kind]
            result = evaluate_source(user, mapping, kind, bindings, start, cutoff)
            errors = consistency_errors([b.boundary for b in bindings])
            result.update(mapping=mapping, issues=errors)
            if errors:
                result.update(complete=False, status='NO DATA')
            groups.append(result)
    if not groups:
        issues.append('Mapping dan binding eksplisit belum lengkap.')
    return {'groups': groups, 'issues': issues, 'ready': not issues and bool(groups) and all(g['complete'] for g in groups),
            'complete_count': sum(g['complete'] for g in groups), 'total': len(groups)}


def what_if(user, version, mapping_id, kind, observed, thresholds, start, cutoff):
    check_actor(user, 'view_riskappetiteversion', [version.statement.owner_id])
    if version.year != start.year or not version.start <= start <= cutoff <= version.end:
        raise ValidationError('Periode skenario tidak dicakup oleh versi RAS.')
    mapping = version.mappings.get(pk=mapping_id)
    selected = list(binding_rows(version).filter(mapping=mapping, source_kind=kind))
    for binding in selected:
        validate_binding(binding, start=start, cutoff=cutoff)
    rows = []
    for binding in selected:
        boundary = copy(binding.boundary)
        if boundary.kind in thresholds:
            boundary.value = decimal_value(thresholds[boundary.kind])
        rows.append(boundary)
    errors = consistency_errors(rows)
    if errors:
        raise ValidationError(errors)
    value = decimal_value(observed)
    results = [{'kind': b.kind, 'boundary': b, **compare_boundary(b, value)} for b in rows]
    return {'rows': results, **summarize(results), 'hypothetical': True}


@transaction.atomic
def create_snapshot(user, version_id, start):
    from .views import versions
    check_actor(user, 'add_riskappetitesnapshot')
    version = versions(user).select_for_update().get(pk=version_id)
    cutoff = period_end(start)
    if start.day != 1 or cutoff >= timezone.localdate():
        raise ValidationError('Snapshot resmi hanya untuk satu bulan penuh yang sudah ditutup.')
    if not policy_ready(version, start, cutoff):
        raise ValidationError('Versi RAS belum efektif pada periode evaluasi.')
    if RiskAppetiteSnapshot.objects.filter(version=version, period=start).exists():
        raise ValidationError('Snapshot versi/periode sudah tersimpan; histori tidak ditimpa.')
    policy_grant = policy_authorization(version, start, cutoff, historical=True, strict=True)
    preview = version_preview(user, version, start, cutoff)
    if not preview['ready']:
        raise ValidationError(preview['issues'] or ['Data, hak akses sumber, atau boundary belum lengkap.'])
    grants = {policy_grant.pk} if policy_grant else set()
    for binding in binding_rows(version):
        validate_binding(binding, start=start, cutoff=cutoff, historical=True)
        if binding.source_kind == 'mrr_kri':
            auth = cross_unit_authorization(version, binding.mapping.kri, start, cutoff, historical=True)
            if auth:
                grants.add(auth.pk)
    from .models import RiskAppetiteAuthorization, RiskAppetiteAuthorizationEvent
    groups = []
    for group in preview['groups']:
        groups.append({k: v for k, v in group.items() if k not in ('mapping', 'rows')} | {
            'risk_id': group['mapping'].risk_id,
            'rows': [{k: v for k, v in row.items() if k != 'boundary'} | {
                'boundary_id': row['boundary'].pk} for row in group['rows']]})
    doc = version.document
    payload = json_data({
        'schema': 'raf-evaluation-v1', 'engine': 'raf-3b-v1', 'official': True,
        'period': start, 'cutoff': cutoff, 'evaluated_at': timezone.now(),
        'policy': RiskAppetiteVersion.objects.filter(pk=version.pk).values().get(),
        'statement': {'id': version.statement_id, 'code': version.statement.code, 'owner_id': version.statement.owner_id},
        'document': {field.name: field.value_from_object(doc) for field in doc._meta.concrete_fields},
        'boundaries': list(version.boundaries.values()), 'mappings': list(version.mappings.values()),
        'bindings': list(binding_rows(version).values()),
        'risk_context': [dict(id=m.risk_id, summary_id=m.risk.summary_id, year=m.risk.summary.tahun,
            category_id=m.risk.kategori_risiko_id, category=str(m.risk.kategori_risiko),
            taxonomy_id=m.risk.taksonomi_t3_id, taxonomy=str(m.risk.taksonomi_t3),
            objective=m.risk.sasaran_korporat, event=m.risk.peristiwa_risiko,
            owners=list(m.risk.relasi_unit.values('unit_bisnis_id','role'))) for m in version.mappings.select_related('risk')],
        'policy_events': list(version.events.values()),
        'authorizations': list(RiskAppetiteAuthorization.objects.filter(pk__in=grants).values()),
        'authorization_events': list(RiskAppetiteAuthorizationEvent.objects.filter(authorization_id__in=grants).values()),
        'groups': groups,
    })
    return RiskAppetiteSnapshot.objects.create(version=version, period=start, actor=user, payload=payload, digest=digest(payload))
