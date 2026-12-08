#!/usr/bin/env python3
"""Correct only the probability of audited KSPI November 2026 detail rows."""
import argparse
from datetime import date, datetime, timezone
from decimal import Decimal
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

REPORT_ID = 145
CODE = 'MRR-SPI-2026-11'
ITEM_IDS = (2618, 2619, 2620)
PROBABILITY_FIELD = 'realisasi_nilai_probabilitas'
NEW_VALUE = Decimal('4.00')
TITLE = ('Rekomendasi audit internal SPI PLN Batam Dan PT PLN (Persero) '
         'tidak ditindaklanjuti sesuai waktu yang ditentukan')
RUNTIME_SHA = '96e8d5e9609f5e3e180f4c4e4edb61ae66b66b9e885308f2b00d970fa08f9baf'


def normalized(value):
    return ' '.join(str(value or '').split()).casefold()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def state(report_model, item_model):
    """A stable snapshot verifies that no other MRR row or column changed."""
    return {
        'reports': list(report_model.objects.order_by('pk').values()),
        'items': list(item_model.objects.order_by('pk').values()),
    }


def correct(*, apply=False, report_model=None, item_model=None, audit_dir=None):
    from django.db import transaction
    if report_model is None or item_model is None:
        from monthly_report.models import MonthlyRiskReport, MonthlyRiskReportItem
        report_model, item_model = MonthlyRiskReport, MonthlyRiskReportItem
    with transaction.atomic():
        report = report_model.objects.select_for_update().select_related(
            'periode', 'reassessment__unit_bisnis').get(pk=REPORT_ID)
        if (report.kode != CODE or report.versi != 1
                or normalized(report.reassessment.unit_bisnis) != 'kspi'
                or report.periode.tanggal_mulai != date(2026, 11, 1)
                or report.periode.tanggal_selesai != date(2026, 11, 30)):
            raise ValueError('Identitas laporan berbeda dari audit KSPI November.')
        if report.status != 'draft' or report.approved_at is not None:
            raise ValueError('Report 145 bukan draft yang belum disetujui; koreksi dihentikan.')
        items = list(item_model.objects.select_for_update().filter(
            report_id=REPORT_ID, pk__in=ITEM_IDS).select_related('risk_event').order_by('pk'))
        if tuple(item.pk for item in items) != ITEM_IDS:
            raise ValueError('Tiga ID detail hasil audit tidak lengkap.')
        previous = {}
        field = item_model._meta.get_field(PROBABILITY_FIELD)
        new_value = field.clean(NEW_VALUE, items[0])
        for item in items:
            risk = item.risk_event
            if (str(risk.no_item).strip() != '1'
                    or normalized(risk.peristiwa_risiko) != normalized(TITLE)
                    or risk.jenis_risiko != 'kualitatif'):
                raise ValueError(f'Identitas/jenis risiko item {item.pk} berubah sejak audit.')
            old = getattr(item, PROBABILITY_FIELD)
            allowed = {Decimal('4.00')} if item.pk == 2618 else {Decimal('4.00'), Decimal('8.00')}
            if old not in allowed:
                raise ValueError(f'Probabilitas item {item.pk} berbeda dari audit; tidak ditimpa.')
            previous[item.pk] = old
        before = state(report_model, item_model)
        expected = json.loads(canonical(before))
        pk_name = item_model._meta.pk.attname
        for row in expected['items']:
            if row[pk_name] in ITEM_IDS:
                row[PROBABILITY_FIELD] = str(new_value.quantize(Decimal('.01')))
        if apply and audit_dir:
            Path(audit_dir, 'before.json').write_text(canonical({
                'report_id': REPORT_ID, 'probabilities': previous,
                'rows': [row for row in before['items'] if row[pk_name] in ITEM_IDS],
                'report': next(row for row in before['reports']
                               if row[report_model._meta.pk.attname] == REPORT_ID),
            }) + '\n')
        changes = []
        for item in items:
            old = previous[item.pk]
            if old == NEW_VALUE:
                continue
            # A bounded data correction: qualitative probabilities have no
            # automatic scale/exposure derivation. Updating this one field
            # preserves manual assessments and avoids unrelated save side effects.
            count = item_model.objects.filter(
                pk=item.pk, report_id=REPORT_ID,
                report__status='draft', report__approved_at__isnull=True,
                **{PROBABILITY_FIELD: old},
            ).update(**{PROBABILITY_FIELD: new_value})
            if count != 1:
                raise ValueError('Data berubah bersamaan; seluruh koreksi dibatalkan.')
            changes.append({'item_id': item.pk, 'before': str(old), 'after': str(NEW_VALUE)})
        after = state(report_model, item_model)
        if canonical(after) != canonical(expected):
            raise ValueError('Ada perubahan di luar probabilitas target; seluruh koreksi dibatalkan.')
        result = {
            'report_id': REPORT_ID, 'code': CODE, 'status': report.status,
            'mode': 'APPLY' if apply else 'DRY_RUN_ROLLBACK',
            'item_ids': ITEM_IDS, 'changes': changes,
            'before_sha256': fingerprint(before), 'after_sha256': fingerprint(after),
            'after_rows': [row for row in after['items'] if row[pk_name] in ITEM_IDS],
            'scope': 'Only realisasi_nilai_probabilitas; qualitative exposure/scales remain manual.',
        }
        print('MODE:', result['mode'], '| REPORT:', report.pk, report.kode, flush=True)
        for item in items:
            print(f'ITEM {item.pk}: {previous[item.pk]}% -> {NEW_VALUE}%', flush=True)
        if not apply:
            transaction.set_rollback(True)
            print('DRY-RUN PASS: transaksi dibatalkan.', flush=True)
    return result


def runtime_for(production):
    script = Path.home() / 'prisma_ops_nov.PtkiCC/bid_ops_nov_2026/run.py'
    if not script.is_file() or hashlib.sha256(script.read_bytes()).hexdigest() != RUNTIME_SHA:
        raise ValueError('Helper konfigurasi produksi tidak ditemukan atau berubah.')
    spec = importlib.util.spec_from_file_location('prisma_spi_runtime', script)
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    runtime.verify_package()
    env, _ = runtime.service_environment(production)
    if env['DJANGO_SETTINGS_MODULE'] != 'riskproject.settings.prod':
        raise ValueError('Layanan tidak memakai settings.prod.')
    os.environ.update(env)
    return runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    production = (Path.home() / 'erm').resolve(strict=True)
    runtime = runtime_for(production)
    sys.path.insert(0, str(production))
    os.chdir(production)
    from django.conf import settings
    config = settings.DATABASES['default']
    source = Path(config['NAME']).resolve(strict=True)
    if (config['ENGINE'] != 'django.db.backends.sqlite3'
            or source != production / 'db.sqlite3' or settings.DATABASE_ROUTERS):
        raise ValueError('Database/routing berbeda dari konfigurasi produksi yang diaudit.')
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.CACHES = {name: {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}
                       for name in settings.CACHES}
    parent = Path.home() / 'prisma_import_backups'
    parent.mkdir(mode=0o700, exist_ok=True)
    def deny(*args, **kwargs):
        raise RuntimeError('Koneksi keluar ditahan dalam proses koreksi.')
    with (parent / 'spi145_probability.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        audit_dir = Path(tempfile.mkdtemp(prefix='spi145_probability_', dir=parent))
        print('SETTINGS:', settings.SETTINGS_MODULE, '| DATABASE:', source, flush=True)
        print('AUDIT:', audit_dir, flush=True)
        with patch.object(socket.socket, 'connect', deny), patch.object(socket.socket, 'connect_ex', deny):
            import django
            django.setup()
            from django.db import connections
            dry = correct(apply=False)
            (audit_dir / 'dry_run.json').write_text(canonical(dry) + '\n')
            if not args.apply:
                connections.close_all()
                print('SELESAI: dry-run saja; tidak ada perubahan disimpan.', flush=True)
                return
            connections.close_all()
            backup = audit_dir / 'before.sqlite3'
            runtime.snapshot(source, backup)
            print('BACKUP:', backup, flush=True)
            result = correct(apply=True, audit_dir=audit_dir)
            result.update({'backup': str(backup), 'database': str(source),
                           'applied_at': datetime.now(timezone.utc).isoformat(),
                           'reason': 'Koreksi tiga baris risiko KSPI November menjadi 4% sesuai instruksi pengguna.'})
            try:
                (audit_dir / 'receipt.json').write_text(canonical(result) + '\n')
            except Exception:
                print('COMMIT SUDAH TERJADI: penulisan receipt gagal; periksa data sebelum langkah berikutnya.', flush=True)
                raise
            connections.close_all()
        print('CORRECTION PASS: report 145; item 2618, 2619, 2620 semuanya 4.00%.', flush=True)
        print('RECEIPT:', audit_dir / 'receipt.json', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        raise SystemExit('STOP: ' + (str(exc) or type(exc).__name__))
