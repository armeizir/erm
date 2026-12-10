from django.db import migrations, models
import django.db.models.deletion


def clauses():
    table = 'risk_appetite_riskappetitebinding'
    boundary = 'risk_appetite_riskappetiteboundary'
    mapping = 'risk_appetite_riskappetitemapping'
    version = 'risk_appetite_riskappetiteversion'
    def status(ref):
        return f"(SELECT v.status FROM {version} v JOIN {boundary} b ON b.version_id=v.id WHERE b.id={ref}.boundary_id) IS NOT 'Draft'"
    def invalid(ref):
        return (f"(SELECT version_id FROM {boundary} WHERE id={ref}.boundary_id) IS NOT "
                f"(SELECT version_id FROM {mapping} WHERE id={ref}.mapping_id) OR "
                f"({ref}.source_kind='metric_actual' AND (SELECT metric_id FROM {mapping} WHERE id={ref}.mapping_id) IS NULL) OR "
                f"({ref}.source_kind='mrr_kri' AND (SELECT kri_id FROM {mapping} WHERE id={ref}.mapping_id) IS NULL)")
    yield 'raf_binding_insert', f'BEFORE INSERT ON {table} WHEN {status("NEW")} OR {invalid("NEW")}'
    yield 'raf_binding_update', f'BEFORE UPDATE ON {table} WHEN {status("OLD")} OR {status("NEW")} OR {invalid("NEW")}'
    yield 'raf_binding_delete', f'BEFORE DELETE ON {table} WHEN {status("OLD")}'
    # Freeze the selected parent rows until the draft binding is removed. This
    # prevents silent retargeting, even via QuerySet.update or raw SQL.
    for name, parent, fk, fields in [
        ('boundary', boundary, 'boundary_id', 'version_id kind measure value unit horizon direction operator source'),
        ('mapping', mapping, 'mapping_id', 'version_id risk_id metric_id kri_id'),
    ]:
        changed = ' OR '.join(f'OLD.{field} IS NOT NEW.{field}' for field in fields.split())
        yield f'raf_binding_freeze_{name}', (f'BEFORE UPDATE ON {parent} WHEN ({changed}) AND '
                f'EXISTS (SELECT 1 FROM {table} WHERE {fk}=OLD.id)')
    yield 'raf_binding_freeze_year', (f'BEFORE UPDATE OF year ON {version} WHEN OLD.year IS NOT NEW.year AND '
        f'EXISTS (SELECT 1 FROM {table} x JOIN {boundary} b ON b.id=x.boundary_id WHERE b.version_id=OLD.id)')


def install(apps, editor):
    if editor.connection.vendor != 'sqlite':
        raise RuntimeError('RAF 2B hanya mendukung SQLite pada baseline saat ini.')
    for name, clause in clauses():
        editor.execute(f"CREATE TRIGGER {name} {clause} BEGIN SELECT RAISE(ABORT, 'RAF binding is locked or invalid'); END")


def remove(apps, editor):
    # Reversal is safe only before business bindings have been recorded.
    Binding = apps.get_model('risk_appetite', 'RiskAppetiteBinding')
    if Binding.objects.using(editor.connection.alias).exists():
        raise RuntimeError('Rollback schema ditolak: terdapat binding bisnis. Jangan hapus histori; tinjau backup.')
    for name, _ in clauses():
        editor.execute(f'DROP TRIGGER {name}')


class Migration(migrations.Migration):
    dependencies = [('risk_appetite', '0002_policy_guards')]
    operations = [
        migrations.CreateModel(name='RiskAppetiteBinding', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('source_kind', models.CharField(choices=[('metric_actual', 'Histori aktual Risk Metric'), ('mrr_kri', 'KRI laporan bulanan (MRR)')], max_length=20, verbose_name='Sumber aktual')),
            ('rationale', models.TextField(max_length=2000, verbose_name='Alasan pengikatan')),
            ('boundary', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='bindings', to='risk_appetite.riskappetiteboundary')),
            ('mapping', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='bindings', to='risk_appetite.riskappetitemapping')),
        ], options={'constraints': [models.UniqueConstraint(fields=('boundary', 'mapping'), name='raf_binding_boundary_mapping_uniq'),
                                   models.CheckConstraint(condition=models.Q(source_kind__in=['metric_actual', 'mrr_kri']), name='raf_binding_valid_source')]}),
        migrations.RunPython(install, remove),
    ]
