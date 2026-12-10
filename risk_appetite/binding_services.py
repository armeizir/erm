"""RAF 2B: explicit operational monthly bindings. No evaluation or outbound I/O."""
from django.core.exceptions import ValidationError
from .mapping_services import boundary_candidates


def validate_binding(binding, *, start=None, cutoff=None, historical=False):
    b, m = binding.boundary, binding.mapping
    v = b.version
    if m.version_id != b.version_id:
        raise ValidationError('Boundary dan mapping harus dari versi RAS yang sama.')
    if not (binding.rationale or '').strip():
        raise ValidationError('Alasan pengikatan wajib diisi.')
    start, cutoff = start or v.start, cutoff or v.end
    owner = v.statement.owner_id
    if not v.statement.owner.organization_unit_mappings.filter(aktif=True).exists():
        raise ValidationError("Unit risk owner tidak aktif.")
    if m.risk.summary.tahun != v.year or not m.risk.relasi_unit.filter(unit_bisnis_id=owner).exists():
        raise ValidationError('Risiko harus sesuai tahun dan relasi pemilik RAS.')
    if binding.source_kind == 'metric_actual':
        metric = m.metric if m.metric_id else None
        if metric is None or not metric.is_active or metric.corporate_risk_item_id != m.risk_id:
            raise ValidationError('Mapping tidak memiliki Risk Metric aktif yang sesuai.')
        unit = metric.unit
        direction = {'increase': 'Naik', 'decrease': 'Turun'}.get(metric.direction)
    elif binding.source_kind == 'mrr_kri':
        source = m.kri if m.kri_id else None
        if source is None or source.risiko_korporat_id != m.risk_id:
            raise ValidationError('Mapping tidak memiliki sumber KRI yang sesuai.')
        item = source.reassessment_item
        if (not item.is_active or item.unit_bisnis_id != item.summary.unit_bisnis_id
                or item.summary.tahun != v.year or not (item.key_risk_indicators or '').strip()):
            raise ValidationError('Sumber KRI tidak aktif, belum didefinisikan, atau tidak sesuai unit/tahun.')
        from .authorization_services import cross_unit_authorization
        cross_unit_authorization(v, source, start, cutoff, historical=historical)
        if (item.valid_from and item.valid_from > start) or (item.valid_to and item.valid_to < cutoff):
            raise ValidationError("Masa berlaku KRI tidak mencakup periode.")
        unit = item.unit_satuan_kri
        direction = {'lower_better': 'Naik', 'higher_better': 'Turun'}.get(item.kri_threshold_direction)
    else:
        raise ValidationError('Jenis sumber tidak didukung.')
    if not boundary_candidates([b], unit, direction):
        raise ValidationError('Hanya boundary Operasional bulanan dengan satuan dan arah yang sama dapat diikat pada tahap 2B.')


def binding_rows(version):
    from .models import RiskAppetiteBinding
    return RiskAppetiteBinding.objects.filter(boundary__version=version).select_related(
        'boundary__version__statement', 'mapping__risk__summary', 'mapping__metric',
        'mapping__kri__reassessment_item__summary').order_by('boundary_id', 'mapping_id', 'pk')


def check_version_bindings(version):
    """Existing unbound policies may still follow their legacy workflow, not be evaluated."""
    for binding in binding_rows(version):
        validate_binding(binding)
