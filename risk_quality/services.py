"""Read-only diagnostics. Findings are review prompts, never risk ratings."""
from collections import Counter
from html import unescape
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.apps import apps
from django.core.exceptions import FieldError
from django.db import DatabaseError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.html import strip_tags

VERSION = '1.0.0'


def blank(value):
    if value is None:
        return True
    if isinstance(value, str):
        return not unescape(strip_tags(value)).replace('\xa0', ' ').strip()
    return False


def numeric_findings(row, impact, probability, exposure):
    """Only the explicitly named monetary/percentage fields, never ordinal scores."""
    result = []
    values = []
    for key in (impact, probability, exposure):
        value = row.get(key)
        if value is None:
            values.append(None)
            continue
        try:
            value = Decimal(str(value))
            if not value.is_finite():
                raise InvalidOperation
        except (InvalidOperation, ValueError, TypeError):
            result.append(('measurement_invalid', key, 'Nilai numerik tidak valid.'))
            value = None
        values.append(value)
    d, p, e = values
    if p is not None and not 0 <= p <= 100:
        result.append(('probability_range', probability, 'Probabilitas persentase di luar 0 sampai 100.'))
    if d is not None and d < 0:
        result.append(('negative_impact', impact, 'Nilai dampak negatif perlu telaah makna/metode.'))
    if e is not None and e < 0:
        result.append(('negative_exposure', exposure, 'Eksposur negatif perlu telaah.'))
    if any(v is not None for v in values) and (d is None or p is None):
        result.append(('measurement_incomplete', probability, 'Dampak dan probabilitas persentase belum lengkap.'))
    if d is not None and p is not None and d >= 0 and 0 <= p <= 100:
        expected = (d * p / Decimal(100)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
        if e is None:
            result.append(('exposure_missing', exposure, 'Eksposur belum tersedia; periksa melalui alur sumber.'))
        elif abs(e - expected) > Decimal('.01'):
            result.append(('exposure_mismatch', exposure, 'Eksposur berbeda dari dampak x probabilitas (%) / 100; telaah metode sumber.'))
    return result


class Audit:
    def __init__(self, as_of=None, sample_limit=100):
        self.day = as_of or timezone.localdate()
        self.limit = max(0, min(int(sample_limit), 500))
        self.counts = Counter()
        self.samples = []
        self.coverage = []

    def add(self, label, pk, code, field, message):
        self.counts[code] += 1
        if len(self.samples) < self.limit:
            self.samples.append(dict(model=label, pk=str(pk), code=code, field=field, message=message))

    def model(self, label):
        try:
            return apps.get_model(label)
        except LookupError:
            self.coverage.append(dict(model=label, status='unsupported', rows=0, note='Model tidak tersedia; fitur belum dapat dinilai.'))
            return None

    def rows(self, label, required, callback, active=False):
        model = self.model(label)
        if model is None:
            return
        fields = {f.name: f for f in model._meta.concrete_fields}
        missing = sorted(set(required) - fields.keys())
        if missing:
            self.coverage.append(dict(model=label, status='unsupported', rows=0, note='Adapter belum cocok. Kolom: ' + ', '.join(missing)))
            return
        qs = model._default_manager.all().order_by('pk')
        if active and 'is_active' in fields:
            qs = qs.filter(is_active=True)
        if active:
            for key, op in [('valid_from', 'lte'), ('valid_to', 'gte')]:
                if key in fields:
                    qs = qs.filter(Q(**{key + '__isnull': True}) | Q(**{key + '__' + op: self.day}))
        selected = ['pk'] + [key for key in required if key != 'pk']
        # One savepoint per adapter: a missing table must not poison other reads.
        samples_before = len(self.samples)
        counts_before = self.counts.copy()
        count = 0
        try:
            with transaction.atomic():
                for row in qs.values(*selected).iterator(chunk_size=500):
                    callback(model, row)
                    count += 1
        except DatabaseError:
            self.counts = counts_before
            del self.samples[samples_before:]
            self.coverage.append(dict(model=label, status='error', rows=0, note='Pembacaan gagal; periksa migrasi dan database lokal. Detail internal tidak ditampilkan.'))
        else:
            self.coverage.append(dict(model=label, status='checked' if count else 'no_data', rows=count, note='Pemeriksaan sesuai adapter; bukan kesimpulan efektivitas risiko/kontrol.'))

    def required_text(self, model, row, keys):
        for key in keys:
            if blank(row[key]):
                self.add(model._meta.label, row['pk'], 'required_missing', key, 'Informasi belum diisi; perlu telaah pemilik risiko.')

    def run(self, scope='all'):
        if scope not in {'all', 'unit', 'corporate'}:
            raise ValueError('Lingkup tidak dikenal.')
        if scope in {'all', 'unit'}:
            self.unit()
        if scope in {'all', 'corporate'}:
            self.corporate()
        self.spin()
        self.ews()
        unresolved = any(c['status'] in {'error', 'unsupported', 'no_data'} for c in self.coverage)
        total = sum(self.counts.values())
        return dict(version=VERSION, as_of=str(self.day), scope=scope,
                    status='needs_review' if total else 'incomplete' if unresolved else 'no_findings_in_checked_rules',
                    total_findings=total, counts=dict(sorted(self.counts.items())), samples=self.samples,
                    sample_limit=self.limit, omitted_samples=max(0, total - len(self.samples)), coverage=self.coverage,
                    note='Temuan adalah permintaan telaah kualitas data. Tidak mengubah nilai/status risiko. Nol temuan bukan sertifikasi efektivitas. Risiko unit dibatasi aktif dan masa berlaku; korporat mencakup seluruh baris termasuk periode historis. SPIN dan EWS diperiksa lintas lingkup.')

    def unit(self):
        core = ['peristiwa_risiko', 'penyebab_risiko', 'key_risk_indicators', 'unit_satuan_kri',
                'threshold_aman', 'threshold_hati_hati', 'threshold_bahaya', 'kri_threshold_direction',
                'existing_control', 'jenis_risiko', 'km_item', 'unit_bisnis']
        def review(model, row):
            self.required_text(model, row, ['peristiwa_risiko', 'penyebab_risiko', 'existing_control'])
            for key in ['km_item', 'unit_bisnis']:
                if row[key] is None:
                    self.add(model._meta.label, row['pk'], 'objective_owner_missing', key, 'Relasi sasaran KM atau unit pemilik belum tersedia.')
            if row['jenis_risiko'] not in {'kuantitatif', 'kualitatif'}:
                self.add(model._meta.label, row['pk'], 'risk_type_missing', 'jenis_risiko', 'Jenis risiko belum ditetapkan; rumus tidak dipaksakan.')
            self.kri(model, row)
        self.rows('risk.ReAssessmentItem', core, review, active=True)
        for quarter in range(1, 5):
            keys = [f'nilai_dampak_q{quarter}', f'nilai_probabilitas_q{quarter}', f'eksposur_risiko_q{quarter}']
            def measurement(model, row, keys=keys):
                if row['jenis_risiko'] == 'kuantitatif':
                    if all(row[k] is None for k in keys):
                        self.add(model._meta.label, row['pk'], 'measurement_absent', keys[0], 'Data kuantitatif triwulan belum tersedia; periksa periode dan target sumber.')
                    for code, field, msg in numeric_findings(row, *keys):
                        self.add(model._meta.label, row['pk'], code, field, msg)
            self.rows('risk.ReAssessmentItem', ['jenis_risiko', *keys], measurement, active=True)

    def kri(self, model, row):
        if blank(row['key_risk_indicators']):
            self.add(model._meta.label, row['pk'], 'kri_missing', 'key_risk_indicators', 'KRI belum tersedia; bukan status aman.')
        else:
            for key in ['unit_satuan_kri', 'threshold_aman', 'threshold_hati_hati', 'threshold_bahaya']:
                if blank(row[key]):
                    self.add(model._meta.label, row['pk'], 'kri_definition_incomplete', key, 'Definisi/satuan/batas KRI belum lengkap; batas teks tidak ditafsirkan otomatis.')
            if 'kri_threshold_direction' in row and row['kri_threshold_direction'] not in {'higher_better', 'lower_better'}:
                self.add(model._meta.label, row['pk'], 'kri_direction_missing', 'kri_threshold_direction', 'Arah KRI belum ditetapkan.')

    def corporate(self):
        def objective(model, row):
            self.required_text(model, row, ['peristiwa_risiko', 'sasaran_korporat'])
            if row['rkap_item'] is None:
                self.add(model._meta.label, row['pk'], 'rkap_link_review', 'rkap_item', 'Belum ada relasi RKAP. Telaah relevansi; tidak semua sasaran perlu dipaksakan ke item RKAP.')
        self.rows('risk.ProfilRisikoKorporatItem', ['peristiwa_risiko', 'sasaran_korporat', 'rkap_item'], objective)
        keys = ['penyebab_risiko', 'existing_control', 'pemilik_risiko', 'key_risk_indicators', 'unit_satuan_kri', 'threshold_aman', 'threshold_hati_hati', 'threshold_bahaya']
        def cause(model, row):
            self.required_text(model, row, ['penyebab_risiko', 'existing_control'])
            if row['pemilik_risiko'] is None:
                self.add(model._meta.label, row['pk'], 'owner_missing', 'pemilik_risiko', 'Pemilik penyebab risiko belum ditetapkan.')
            self.kri(model, row)
        self.rows('risk.ProfilRisikoKorporatPenyebab', keys, cause)
        def quantity(model, row):
            if all(row[k] is None for k in ['nilai_dampak', 'probabilitas', 'eksposur']):
                self.add(model._meta.label, row['pk'], 'measurement_absent', 'nilai_dampak', 'Data inheren kuantitatif belum tersedia.')
            for code, field, msg in numeric_findings(row, 'nilai_dampak', 'probabilitas', 'eksposur'):
                self.add(model._meta.label, row['pk'], code, field, msg)
        self.rows('risk.RisikoInherenKuantitatif', ['nilai_dampak', 'probabilitas', 'eksposur'], quantity)

    def spin(self):
        labels = []
        for app in ('spin', 'icofr'):
            try:
                model = apps.get_model(app, 'SPINRiskLink')
            except LookupError:
                continue
            labels.append(model._meta.label)
        if len(labels) != 1:
            self.coverage.append(dict(model='SPINRiskLink', status='unsupported', rows=0, note='Pilih adapter: tidak ada atau ada lebih dari satu model SPINRiskLink. Nama app tidak diubah.'))
            return
        def link(model, row):
            if bool(row['risk_item']) == bool(row['corporate_risk']):
                self.add(model._meta.label, row['pk'], 'spin_target_invalid', 'risk_item', 'Pemetaan harus menunjuk tepat satu risiko unit atau korporat.')
            if blank(row['rationale']):
                self.add(model._meta.label, row['pk'], 'spin_rationale_missing', 'rationale', 'Dasar keterkaitan risiko dan kontrol belum tersedia.')
        self.rows(labels[0], ['risk_item', 'corporate_risk', 'active', 'rationale'], lambda m, r: link(m, r) if r['active'] else None)
        # Mapping coverage is queried separately; no inference about CSA effectiveness.
        Link = apps.get_model(labels[0])
        for target, field in [('risk.ReAssessmentItem', 'risk_item'), ('risk.ProfilRisikoKorporatItem', 'corporate_risk')]:
            try:
                with transaction.atomic():
                    other = 'corporate_risk' if field == 'risk_item' else 'risk_item'
                    pairs = Link._default_manager.filter(active=True, **{other + '__isnull': True}).exclude(**{field + '__isnull': True}).values_list(field, 'rationale')
                    mapped_ids = {pk for pk, rationale in pairs if not blank(rationale)}
            except (DatabaseError, FieldError):
                self.coverage.append(dict(model=labels[0], status='error', rows=0, note='Cakupan pemetaan SPIN belum dapat diperiksa.'))
                return
            def mapped(model, row, field=field, mapped_ids=mapped_ids):
                if row['pk'] not in mapped_ids:
                    self.add(model._meta.label, row['pk'], 'spin_mapping_review', field, 'Belum ada pemetaan SPIN aktif. Telaah apakah kontrol RCM relevan; jangan memetakan otomatis.')
            self.rows(target, [], mapped, active=field == 'risk_item')

    def ews(self):
        def rule(model, row):
            if not row['active']:
                return
            if row['last_level'] in {'', 'insufficient'}:
                self.add(model._meta.label, row['pk'], 'ews_data_insufficient', 'last_level', 'Aturan aktif belum mempunyai hasil evaluasi memadai; bukan status aman.')
            w, c = row['warning'], row['critical']
            if w is None or c is None or row['direction'] not in {'high', 'low'} or (row['direction'] == 'high' and w >= c) or (row['direction'] == 'low' and w <= c):
                self.add(model._meta.label, row['pk'], 'ews_threshold_invalid', 'critical', 'Arah atau urutan batas EWS perlu diperiksa.')
        self.rows('risk.EWSRule', ['active', 'last_level', 'warning', 'critical', 'direction'], rule)
        def alert(model, row):
            if row['state'] == 'sent' and row['followup_state'] != 'closed':
                if row['due_date'] is None:
                    self.add(model._meta.label, row['pk'], 'ews_due_missing', 'due_date', 'EWS terkirim belum mempunyai tenggat tindak lanjut.')
                elif row['due_date'] < self.day:
                    self.add(model._meta.label, row['pk'], 'ews_followup_overdue', 'due_date', 'Tenggat tindak lanjut EWS telah lewat dan belum ditutup.')
            if row['state'] == 'sent' and (row['reviewed_by'] is None or row['reviewed_at'] is None):
                self.add(model._meta.label, row['pk'], 'ews_review_missing', 'reviewed_by', 'Jejak persetujuan pada EWS terkirim belum lengkap; perlu pemeriksaan.')
        self.rows('risk.EWSAlert', ['state', 'followup_state', 'due_date', 'reviewed_by', 'reviewed_at'], alert)


def run_audit(as_of=None, sample_limit=100, scope='all'):
    return Audit(as_of=as_of, sample_limit=sample_limit).run(scope=scope)
