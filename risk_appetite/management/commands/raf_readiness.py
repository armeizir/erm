import json
from django.core.management.base import BaseCommand, CommandError
from risk_appetite.readiness_services import readiness_report


class Command(BaseCommand):
    help = 'Read-only RAF technical readiness and immutable evidence verification; no business writes or notifications.'

    def add_arguments(self, parser):
        parser.add_argument('--strict', action='store_true', help='Exit nonzero on failed technical checks.')

    def handle(self, *args, **options):
        report = readiness_report()
        self.stdout.write(json.dumps(report, indent=2, ensure_ascii=False))
        if options['strict'] and not report['technical_ready']:
            raise CommandError('RAF technical readiness failed; see JSON checks.')
