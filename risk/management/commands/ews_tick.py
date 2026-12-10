"""Run every five minutes. No email without explicit --send-approved and prior pairing approval."""
from datetime import timedelta
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from risk.ews_models import EWSRule,EWSAlert,EWSEvent
from risk.ews_services import evaluate_rule,send_approved,EWSError,snapshot_for

class Command(BaseCommand):
    help='Evaluasi EWS dan opsional kirim antrean yang telah disetujui pairing.'
    def add_arguments(self,parser):
        parser.add_argument('--send-approved',action='store_true')
        parser.add_argument('--dry-run',action='store_true',help='Tidak menulis data dan tidak mengirim email.')
    def handle(self,*args,**options):
        from django.conf import settings as _raf_gate_settings
        if not getattr(_raf_gate_settings, "PRISMA_LEGACY_EWS_ENABLED", False):
            from django.core.management.base import CommandError as _raf_gate_error
            raise _raf_gate_error("Legacy EWS belum diaktifkan.")
        if options['dry_run']:
            for rule in EWSRule.objects.filter(active=True).select_related('risk','metric','unit','pic'):
                snap=snapshot_for(rule)
                self.stdout.write(f"Aturan {rule.pk}: {snap['level']}; pairing={snap['pairing_id'] or 'belum ada'}")
            self.stdout.write('DRY-RUN: tidak ada perubahan atau email.')
            return
        # Process death after SMTP claim is uncertain: never automatically retry.
        with transaction.atomic():
            for alert in EWSAlert.objects.select_for_update().filter(state='sending',updated_at__lt=timezone.now()-timedelta(minutes=10)):
                alert.state='uncertain';alert.save(update_fields=['state','updated_at'])
                EWSEvent.objects.create(alert=alert,action='worker_interrupted',detail='Periksa SMTP; tidak dikirim ulang otomatis.')
        failed=0
        for pk in EWSRule.objects.values_list('pk',flat=True):
            try: evaluate_rule(pk)
            except Exception as exc:
                failed+=1; self.stderr.write(f'Evaluasi aturan {pk} gagal ({type(exc).__name__}).')
        sent=0
        if options['send_approved']:
            for pk in EWSAlert.objects.filter(state='approved').values_list('pk',flat=True):
                try: sent+=int(send_approved(pk))
                except Exception as exc:
                    failed+=1; self.stderr.write(f'Antrean {pk} belum diproses ({type(exc).__name__}).')
        self.stdout.write(f'Evaluasi selesai. Email diterima SMTP: {sent}; gagal/perlu diperiksa: {failed}.')
        if failed: raise CommandError('Sebagian aturan/antrean perlu diperiksa. Secret tidak ditampilkan.')
