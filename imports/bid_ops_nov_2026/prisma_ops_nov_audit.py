#!/usr/bin/env python3
"""Read-only comparison of existing OPS November reports with the pinned source."""
import hashlib, importlib.util, inspect, json, os, re, socket, sys
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from unittest.mock import patch

EXPECTED = {
    1: ('a5e6ad3e51c3dd771462ccbcf653ba87950067a661b6c3e78a64704a05615ffd', '681e1ad3f2e53be5fd549cd8bcbe8d6acc129ccd7a16eb1b8a36f92a7c67698a'),
    2: ('8e3113aa07d3aa4ff23f8213286566c02e2c7bb497fd9516cd2e4062514171f1', 'bf00492050b84a0ba199195cce13b6d7d438192d9fd9ede1461dc2c0f0bbfbcc'),
    3: ('0777e69b435d00d578c387f9aa8660cbf2c1a5b742019d2a52e44e98059f145d', 'd916b1a279c49854a69551eb1ca33883b2192f930370af934ef8f374b0951783'),
    4: ('bc6ffb72295c9e8d0a5ecd4da41e5adc26eabab4034b83384125c4ea8116a718', 'c3a1a3f86fff5b360a59ddfe5133e51484445691623cdd1bd6db643324d1c4b7'),
    5: ('dcc21c0441499919ec01232cb80114b0b8468f4ea4573f8f73725880bdc4c22b', '763ebb0c7cd6c35db45c8dd60891b8e238a61fdf44940e8e27b6e17faddf6b4c'),
    6: ('b4211c7efd24e7815c12994f8e7915e783465714f925bb5759f0a6999fcbbddc', 'a890f281cbf552261bd096c15884276772e59341bedc07784658b808706c1a09'),
    7: ('aeb1bd9b3a6d6f72407cdee21104caf8e7636852c7ba6f5f4bbab05fa076696b', '9e8a742226b0059897084cf53c47110636cdcc4b0d140d51336d6913930d05a4'),
}

def txt(value):
    return re.sub(r'\s+', ' ', str(value or '')).strip()

def norm(value):
    return re.sub(r'[^a-z0-9]+', ' ', str(value or '').casefold()).strip()

def num(value):
    return None if value is None else str(Decimal(str(value)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()

def scale(obj):
    if obj is None:
        return None
    for name in ('urutan', 'nilai', 'skala', 'level', 'nilai_skala'):
        value = getattr(obj, name, None)
        if value is not None:
            try:
                return int(value)
            except (ValueError, TypeError):
                continue
    return 'SKALA_TIDAK_DIKENALI'

def inspect_reports():
    from django.db import connection, transaction
    from monthly_report.models import MonthlyRiskReport
    from monthly_report import services
    with connection.cursor() as cursor:
        cursor.execute('PRAGMA query_only=ON')
        cursor.execute('PRAGMA query_only')
        if cursor.fetchone()[0] != 1:
            raise RuntimeError('Pembatasan baca saja belum aktif.')
    print('READ ONLY: mode=ro; query_only=1', flush=True)
    results = []
    with transaction.atomic():
        reports = MonthlyRiskReport.objects.filter(
            reassessment__tahun=2026, periode__tanggal_mulai__year=2026,
            periode__tanggal_mulai__month=11).select_related('reassessment__unit_bisnis', 'periode').order_by('pk')
        for report in reports:
            if not re.search(r'\bops\b|\boperasi\b', norm(report.reassessment.unit_bisnis)):
                continue
            print('REPORT:', report.pk, '| KODE:', report.kode, '| VERSI:', report.versi,
                  '| STATUS:', report.status, '| APPROVED_BY_ID:', report.approved_by_id,
                  '| APPROVED_AT:', report.approved_at, flush=True)
            print('PROFIL:', report.reassessment_id, '| UNIT:', report.reassessment.unit_bisnis,
                  '| PERIODE:', report.periode.tanggal_mulai, report.periode.tanggal_selesai,
                  '| COPIED_FROM:', getattr(report, 'copied_from_id', None), flush=True)
            rows = list(report.items.select_related('risk_event', 'realisasi_skala_dampak', 'realisasi_skala_probabilitas').order_by('pk'))
            print('ITEM:', len(rows), '| TOTAL_RISIKO:', report.total_risiko, flush=True)
            seen, matches, different = [], 0, []
            for item in rows:
                no = item.risk_event.no_item
                try:
                    no = int(no)
                except (TypeError, ValueError):
                    pass
                seen.append(no)
                residual = [norm(item.risk_event.peristiwa_risiko).removeprefix('risiko '), norm(item.jenis_risiko),
                    txt(item.realisasi_asumsi_dampak), num(item.realisasi_nilai_dampak), scale(item.realisasi_skala_dampak),
                    num(item.realisasi_nilai_probabilitas), scale(item.realisasi_skala_probabilitas), num(item.realisasi_eksposur),
                    item.realisasi_skor_risiko, norm(item.realisasi_level_risiko), norm(item.efektivitas_perlakuan_risiko)]
                treatment = [txt(item.realisasi_rencana_perlakuan), txt(item.realisasi_output_perlakuan),
                    num(item.realisasi_biaya_perlakuan), num(item.persentase_serapan_biaya), norm(item.realisasi_pic),
                    norm(item.status_rencana_perlakuan), num(item.progress_pelaksanaan_percent),
                    num(item.mitigation_progress_percent), norm(item.mitigation_status),
                    [int(getattr(item, f'realisasi_timeline_{m}') or 0) for m in range(1, 13)]]
                expected = EXPECTED.get(no, ('', ''))
                residual_ok = digest(residual) == expected[0]
                if not residual_ok and item.realisasi_eksposur is not None:
                    # The importer permits a Rp0.01 rounding difference after the
                    # model recomputes exposure from the rounded impact value.
                    for delta in (Decimal('-.01'), Decimal('.01')):
                        candidate = list(residual)
                        candidate[7] = num(item.realisasi_eksposur + delta)
                        residual_ok = residual_ok or digest(candidate) == expected[0]
                treatment_ok = digest(treatment) == expected[1]
                matches += int(residual_ok and treatment_ok)
                if not (residual_ok and treatment_ok):
                    different.append(no)
                kri_present = item.realisasi_nilai_kri is not None or bool(txt(item.realisasi_kri_text))
                print(f'RISIKO {no}: ITEM={item.pk}; RESIDUAL={"COCOK" if residual_ok else "BERBEDA"}; '
                      f'PERLAKUAN={"COCOK" if treatment_ok else "BERBEDA"}; '
                      f'SKOR={item.realisasi_skor_risiko}; P={item.realisasi_nilai_probabilitas}; '
                      f'EKSPOSUR={item.realisasi_eksposur}; BIAYA={item.realisasi_biaya_perlakuan}; '
                      f'PROGRESS={item.progress_pelaksanaan_percent}; KRI={"terisi" if kri_present else "kosong"}', flush=True)
            period_ok = (report.periode.tanggal_mulai == date(2026, 11, 1)
                         and report.periode.tanggal_selesai == date(2026, 11, 30))
            complete = (period_ok and report.total_risiko == 7 and len(rows) == 7
                        and set(seen) == set(EXPECTED) and matches == 7)
            if complete:
                print('SOURCE MATCH: tujuh risiko sesuai kolom data sumber November yang akan diimpor.', flush=True)
            else:
                print('SOURCE DIFFERENCES:', different, '| NOMOR_TERSEDIA:', seen, '| COCOK:', matches, '/7', flush=True)
            results.append({'report_id': report.pk, 'status': report.status, 'matches': complete})
    print('JUMLAH LAPORAN BID OPS NOVEMBER:', len(results), flush=True)
    methods = [name for name, method in inspect.getmembers(MonthlyRiskReport, inspect.isfunction)
               if re.search(r'clone|copy|revis|version|draft|reopen', name, re.I)]
    functions = [name for name, function in inspect.getmembers(services, inspect.isfunction)
                 if re.search(r'clone|copy|revis|version|draft|reopen', name, re.I)]
    print('METODE LAPORAN:', methods, '| LAYANAN:', functions, flush=True)
    print('UNIQUE_TOGETHER:', MonthlyRiskReport._meta.unique_together,
          '| CONSTRAINTS:', [(c.name, getattr(c, 'fields', None)) for c in MonthlyRiskReport._meta.constraints], flush=True)
    print('AUDIT SELESAI: data dan status persetujuan tidak diubah. KRI kosong pada sumber tidak dibandingkan.', flush=True)
    return results

def main():
    production = (Path.home() / 'erm').resolve(strict=True)
    script = Path.home() / 'prisma_ops_nov.PtkiCC/bid_ops_nov_2026/run.py'
    if hashlib.sha256(script.read_bytes()).hexdigest() != '96e8d5e9609f5e3e180f4c4e4edb61ae66b66b9e885308f2b00d970fa08f9baf':
        raise RuntimeError('Versi runner berbeda.')
    spec = importlib.util.spec_from_file_location('ops_runtime', script)
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    runtime.verify_package()
    env, props = runtime.service_environment(production)
    if env['DJANGO_SETTINGS_MODULE'] != 'riskproject.settings.prod':
        raise RuntimeError('Settings layanan berbeda dari prod.')
    os.environ.update(env)
    sys.path.insert(0, str(production))
    os.chdir(production)
    from django.conf import settings
    config = settings.DATABASES['default']
    source = Path(config['NAME']).resolve(strict=True)
    if config['ENGINE'] != 'django.db.backends.sqlite3' or source != production / 'db.sqlite3' or settings.DATABASE_ROUTERS:
        raise RuntimeError('Database/routing berbeda dari konfigurasi yang dituju.')
    config['NAME'] = source.as_uri() + '?mode=ro'
    config['OPTIONS'] = {**config.get('OPTIONS', {}), 'uri': True}
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.CACHES = {name: {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'} for name in settings.CACHES}
    def deny(*args, **kwargs):
        raise RuntimeError('Koneksi keluar ditahan selama audit.')
    print('SETTINGS:', settings.SETTINGS_MODULE, '| DATABASE:', source, flush=True)
    with patch.object(socket.socket, 'connect', deny), patch.object(socket.socket, 'connect_ex', deny):
        import django
        django.setup()
        inspect_reports()

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        raise SystemExit('STOP: ' + str(exc))

