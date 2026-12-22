import os
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from smt.models import ApprovalMail
from smt.electronic_mail import deliver


class Command(BaseCommand):
    help = 'Antrean email persetujuan SMT; default dry run tanpa kirim.'

    def add_arguments(self, parser):
        parser.add_argument('--send', action='store_true')
        parser.add_argument('--limit', type=int, default=20)

    def handle(self, *args, **options):
        limit = options['limit']
        if not 1 <= limit <= 100:
            raise CommandError('Limit 1-100.')
        ids = list(ApprovalMail.objects.filter(state='queued').order_by('pk').values_list('pk', flat=True)[:limit])
        self.stdout.write(f'Mode: {"SEND" if options["send"] else "DRY-RUN"} | {len(ids)} email queued')
        if not options['send']:
            return
        if (settings.SETTINGS_MODULE != 'riskproject.settings.prod'
                or os.environ.get('PRISMA_SMT_APPROVAL_MAIL_ENABLED') != '1'):
            raise CommandError('Pengiriman nyata terkunci; aktifkan hanya pada deployment PROD disetujui.')
        sent = 0
        for pk in ids:
            try:
                sent += bool(deliver(pk))
            except Exception:
                # Do not expose SMTP secrets or recipient data; queued remains queued
                # if configuration failed before claim.
                raise CommandError('SMTP atau database tidak siap. Periksa konfigurasi dan riwayat antrean.') from None
        self.stdout.write(f'SMTP accepted: {sent}; periksa riwayat untuk status lain.')
