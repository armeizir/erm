from django.core.management.base import BaseCommand, CommandError
from risk_quality.services import run_audit
from risk_quality.triage import worklist_csv


class Command(BaseCommand):
    help = 'Ekspor lembar telaah CSV ke stdout; tidak mengubah data atau mengimpor usulan.'

    def add_arguments(self, parser):
        parser.add_argument('--category', choices=['all','data','action','mapping'], default='all')
        parser.add_argument('--sample-limit', type=int, default=500)

    def handle(self, *args, **options):
        if not 0 <= options['sample_limit'] <= 500:
            raise CommandError('sample-limit harus 0 sampai 500.')
        report = run_audit(sample_limit=options['sample_limit'])
        self.stdout.write(worklist_csv(report, options['category']), ending='')
        if report['omitted_samples']:
            self.stderr.write('PERHATIAN: ekspor hanya contoh; sebagian temuan tidak termuat. Periksa kolom contoh_lain_tidak_termuat.')
