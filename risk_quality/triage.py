"""Classify review prompts and export a human-reviewed worklist; no data updates."""
import csv
from collections import defaultdict
from html import unescape
from io import StringIO
from django.apps import apps
from django.core.exceptions import FieldDoesNotExist
from django.db import DatabaseError, transaction
from django.utils.html import strip_tags

MAPPING = {'spin_mapping_review', 'rkap_link_review'}
ACTION = {'ews_followup_overdue', 'ews_review_missing', 'ews_due_missing'}
LABELS = {'data': 'Kelengkapan / konsistensi data', 'action': 'Tindak lanjut operasional', 'mapping': 'Telaah relevansi hubungan'}
# Explicit source fields only. No configuration/credential models are queried.
CONTEXT = {
    'risk.reassessmentitem': ['peristiwa_risiko', 'unit_bisnis__name', 'summary__tahun', 'km_item__indikator_kinerja_kunci'],
    'risk.profilrisikokorporatitem': ['peristiwa_risiko', 'summary__tahun'],
    'risk.profilrisikokorporatpenyebab': ['penyebab_risiko', 'risiko_korporat__peristiwa_risiko', 'risiko_korporat__summary__tahun', 'pemilik_risiko__name'],
    'risk.risikoinherenkuantitatif': ['risiko_korporat__peristiwa_risiko', 'risiko_korporat__summary__tahun'],
    'risk.ewsrule': ['name', 'risk__peristiwa_risiko'],
    'risk.ewsalert': ['rule__name', 'rule__risk__peristiwa_risiko'],
    'icofr.spinrisklink': ['risk_item__peristiwa_risiko', 'corporate_risk__peristiwa_risiko'],
    'spin.spinrisklink': ['risk_item__peristiwa_risiko', 'corporate_risk__peristiwa_risiko'],
}
ALLOWED_VALUES = {
    'peristiwa_risiko', 'penyebab_risiko', 'existing_control', 'km_item', 'unit_bisnis',
    'jenis_risiko', 'key_risk_indicators', 'unit_satuan_kri', 'threshold_aman', 'threshold_hati_hati',
    'threshold_bahaya', 'kri_threshold_direction', 'sasaran_korporat', 'rkap_item', 'pemilik_risiko',
    'nilai_dampak', 'probabilitas', 'eksposur', 'risk_item', 'rationale', 'last_level', 'critical',
    'due_date', 'reviewed_by',
} | {f'{name}_q{q}' for name in ['nilai_dampak', 'nilai_probabilitas', 'eksposur_risiko'] for q in range(1,5)}
# reviewed_by is an ID only; no identity/email fields are followed.


def category(code):
    return 'mapping' if code in MAPPING else 'action' if code in ACTION else 'data'


def summary(report):
    counts = {key: 0 for key in LABELS}
    for code, count in report['counts'].items():
        counts[category(code)] += count
    records = {key: set() for key in LABELS}
    for row in report['samples']:
        records[category(row['code'])].add((row['model'], str(row['pk'])))
    return [dict(key=key, label=LABELS[key], count=counts[key], sample_records=len(records[key])) for key in LABELS]


def path_exists(model, path):
    current = model
    try:
        parts = path.split('__')
        for i, part in enumerate(parts):
            field = current._meta.get_field(part)
            if i < len(parts)-1:
                current = field.related_model
                if current is None:
                    return False
        return True
    except (FieldDoesNotExist, AttributeError):
        return False


def display_text(value, limit=280):
    if value is None:
        return ''
    return ' '.join(unescape(strip_tags(str(value))).split())[:limit]


def enrich(rows):
    groups = defaultdict(list)
    for row in rows:
        row['category'] = category(row['code'])
        row['category_label'] = LABELS[row['category']]
        row['context'] = ''
        row['current_value'] = ''
        row['context_status'] = 'unavailable'
        groups[row['model']].append(row)
    for label, items in groups.items():
        paths = CONTEXT.get(label.lower())
        if paths is None:
            continue
        try:
            model = apps.get_model(label)
        except LookupError:
            continue
        paths = [p for p in paths if path_exists(model, p)]
        fields = sorted({r['field'] for r in items if r['field'] in ALLOWED_VALUES and path_exists(model, r['field'])})
        ids = [r['pk'] for r in items if str(r['pk']).isascii() and str(r['pk']).isdigit()]
        try:
            with transaction.atomic():
                sources = {str(r['pk']): r for r in model._default_manager.filter(pk__in=ids).values('pk', *paths, *fields)}
        except DatabaseError:
            continue
        for item in items:
            source = sources.get(str(item['pk']))
            if source is None:
                item['context_status'] = 'source_missing'
                continue
            item['context_status'] = 'available'
            item['context'] = ' | '.join(display_text(source[p]) for p in paths if source[p] is not None)
            if item['field'] in fields:
                value = source[item['field']]
                item['current_value'] = '' if value is None else str(value)
    return rows


def safe_csv(value):
    text = str(value) if value is not None else ''
    # Protect spreadsheet readers from formulas, including leading whitespace/control chars.
    if text.lstrip(' \t\r\n\x00\x0b\x0c\ufeff').startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r', '\n')):
        return "'" + text
    return text


def worklist_csv(report, selected='all', include_context=True):
    if selected not in {'all', *LABELS}:
        raise ValueError('Kategori tidak dikenal.')
    rows = [dict(r) for r in report['samples'] if selected == 'all' or category(r['code']) == selected]
    if include_context:
        enrich(rows)
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['tanggal_audit', 'kategori', 'model', 'id', 'konteks_sumber', 'kolom', 'nilai_saat_ini',
                     'kode_temuan', 'penjelasan', 'usulan_perbaikan', 'dasar_bukti', 'penanggung_jawab_telaah',
                     'target_selesai', 'status_telaah', 'status_konteks', 'contoh_lain_tidak_termuat'])
    for row in rows:
        writer.writerow([safe_csv(v) for v in [report['as_of'], LABELS[category(row['code'])], row['model'], row['pk'],
                         row.get('context',''), row['field'], row.get('current_value',''), row['code'], row['message'],
                         '', '', '', '', 'Belum ditelaah', row.get('context_status','not_requested'), report['omitted_samples']]])
    return '\ufeff' + output.getvalue()
