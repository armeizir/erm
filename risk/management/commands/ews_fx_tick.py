"""Fetch/evaluate USD EWS, optionally AI; delivery is a separate reviewed queue."""
from datetime import timedelta
from django.core.management.base import BaseCommand,CommandError
from django.db import transaction
from django.utils import timezone
from risk.ews_models import EWSRule,EWSAlert,EWSEvent
from risk.ews_fx_models import FX_SOURCES,EWSFXQuote,EWSFXFeed
from risk.ews_fx_feed import fetch_jisdor,URL,FXFeedError
from risk.ews_services import evaluate_rule,send_approved

class Command(BaseCommand):
    help='Pantau JISDOR dan evaluasi EWS kurs; email hanya via --send-only setelah Pairing menyetujui.'
    def add_arguments(self,p):
        p.add_argument('--dry-run',action='store_true')
        p.add_argument('--probe',action='store_true',help='Uji koneksi BI saja, tanpa akses database/email/AI.')
        group=p.add_mutually_exclusive_group()
        group.add_argument('--with-ai',action='store_true')
        group.add_argument('--send-only',action='store_true')
    def handle(self,*args,**o):
        from django.conf import settings as _raf_gate_settings
        if not getattr(_raf_gate_settings, "PRISMA_LEGACY_EWS_ENABLED", False):
            from django.core.management.base import CommandError as _raf_gate_error
            raise _raf_gate_error("Legacy EWS belum diaktifkan.")
        if o['probe']:
            try:
                day,rate,_=fetch_jisdor(timezone.localdate())
            except FXFeedError as exc:raise CommandError(str(exc)) from None
            self.stdout.write(f'PROBE BI: {day}; Rp {rate} per USD. Tidak ada perubahan atau email.')
            return
        rules=EWSRule.objects.filter(source__in=FX_SOURCES,active=True)
        if o['send_only']:
            sent=0;failed=0
            if not o['dry_run']:
                with transaction.atomic():
                    stale=EWSAlert.objects.select_for_update().filter(rule__source__in=FX_SOURCES,
                        state='sending',updated_at__lt=timezone.now()-timedelta(minutes=10))
                    for alert in stale:
                        alert.state='uncertain';alert.save(update_fields=['state','updated_at'])
                        EWSEvent.objects.create(alert=alert,action='worker_interrupted',
                            detail='Periksa SMTP; tidak diulang otomatis.')
            for alert in EWSAlert.objects.filter(rule__source__in=FX_SOURCES,state='approved'):
                if not o['dry_run']:
                    try:sent+=int(send_approved(alert.pk))
                    except Exception as exc:
                        failed+=1;self.stderr.write(f'Antrean {alert.pk} gagal ({type(exc).__name__}).')
            self.stdout.write('DRY-RUN: tidak ada email.' if o['dry_run'] else f'Email diterima SMTP: {sent}; gagal: {failed}.')
            if failed:raise CommandError('Sebagian antrean EWS kurs perlu diperiksa.')
            return
        if not rules.exists():
            self.stdout.write('Tidak ada aturan kurs aktif. Tidak mengambil kurs, memanggil AI, atau mengirim email.');return
        try:
            day,rate,raw_digest=fetch_jisdor(timezone.localdate())
            self.stdout.write(f'JISDOR USD: tanggal {day}; Rp {rate} per USD.')
            if o['dry_run']:
                self.stdout.write('DRY-RUN: sumber dapat dibaca; tidak menyimpan data, memanggil AI, atau mengirim email.');return
            with transaction.atomic():
                quote,_=EWSFXQuote.objects.get_or_create(date=day,rate=rate,defaults=dict(source_url=URL,raw_digest=raw_digest))
                EWSFXFeed.objects.update_or_create(name='jisdor',defaults=dict(healthy=True,quote=quote,last_attempt=timezone.now(),detail='Publikasi BI berhasil dibaca.'))
        except FXFeedError as exc:
            if not o['dry_run']:
                EWSFXFeed.objects.update_or_create(name='jisdor',defaults=dict(healthy=False,last_attempt=timezone.now(),detail=str(exc)[:150]))
                for pk in rules.values_list('pk',flat=True):evaluate_rule(pk)
            raise CommandError(str(exc)+' Tidak ada email dikirim.') from None
        failures=0
        for rule in rules:
            if o['with_ai']:
                from risk.ews_fx_ai import generate_fx_draft,FXAIError
                try:generate_fx_draft(rule)
                except FXAIError as exc:self.stderr.write(f'Aturan {rule.pk}: {exc}')
            try:
                alert=evaluate_rule(rule.pk)
                self.stdout.write(f'Aturan {rule.pk}: '+(alert.get_level_display()+'; '+alert.get_state_display() if alert else 'Normal; tidak membuat peringatan.'))
            except Exception as exc:
                failures+=1;self.stderr.write(f'Aturan {rule.pk} gagal ({type(exc).__name__}).')
        self.stdout.write('Evaluasi kurs selesai. Tidak ada email dikirim oleh langkah ini.')
        if failures:raise CommandError('Sebagian aturan perlu diperiksa.')
