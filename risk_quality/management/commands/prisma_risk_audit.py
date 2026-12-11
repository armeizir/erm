import json
from datetime import date
from django.core.management.base import BaseCommand, CommandError
from risk_quality.services import run_audit


class Command(BaseCommand):
    help = 'Pemeriksaan kualitas risiko baca-saja; tanpa perubahan, email atau AI.'

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true')
        parser.add_argument('--scope', choices=['all', 'unit', 'corporate'], default='all')
        parser.add_argument('--as-of', help='Tanggal acuan YYYY-MM-DD (default tanggal lokal aplikasi).')
        parser.add_argument('--sample-limit', type=int, default=100)
        parser.add_argument('--fail-on-findings', action='store_true', help='Kode keluar 1 jika ada temuan atau cakupan tidak lengkap.')

    def handle(self, *args, **options):
        try:
            day = date.fromisoformat(options['as_of']) if options['as_of'] else None
        except ValueError as exc:
            raise CommandError('Tanggal harus YYYY-MM-DD.') from exc
        if not 0 <= options['sample_limit'] <= 500:
            raise CommandError('sample-limit harus 0 sampai 500.')
        report = run_audit(as_of=day, sample_limit=options['sample_limit'], scope=options['scope'])
        if options['json']:
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            self.stdout.write('READ-ONLY: tidak ada perubahan database, email, AI atau status risiko.')
            self.stdout.write(f"STATUS: {report['status']} | TEMUAN: {report['total_findings']}")
            for code, count in report['counts'].items():
                self.stdout.write(f'{code}: {count}')
            for item in report['coverage']:
                self.stdout.write(f"CAKUPAN {item['model']}: {item['status']} ({item['rows']} baris)")
            self.stdout.write(report['note'])
        if options['fail_on_findings'] and (report['total_findings'] or any(c['status'] != 'checked' for c in report['coverage'])):
            raise CommandError('Temuan atau cakupan belum lengkap; telaah laporan.')
