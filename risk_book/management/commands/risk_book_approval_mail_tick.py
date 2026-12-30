import os
from collections import Counter
from django.core.management.base import BaseCommand,CommandError
from django.conf import settings
from django.db.models import Count
from risk_book.approval_mail_models import BookApprovalMail
from risk_book.approval_mail import allowed_base,dispatch_one

class Command(BaseCommand):
    help='Preview antrean persetujuan buku; --send membutuhkan pengaktifan eksplisit.'
    def add_arguments(self,parser):
        parser.add_argument('--send',action='store_true')
        parser.add_argument('--base-url',default='')
        parser.add_argument('--limit',type=int,default=50)
    def handle(self,*args,**opts):
        if not 1<=opts['limit']<=100:raise CommandError('Limit harus 1–100.')
        counts={r['state']:r['n'] for r in BookApprovalMail.objects.values('state').annotate(n=Count('pk'))}
        self.stdout.write(f'QUEUE COUNTS: {counts}')
        if not opts['send']:
            self.stdout.write('PREVIEW ONLY: EMAIL DELIVERY NONE');return
        if os.environ.get('RISK_BOOK_MAIL_ENABLED')!='1':raise CommandError('Pengiriman dinonaktifkan; perlu persetujuan aktivasi.')
        if settings.EMAIL_BACKEND!='django.core.mail.backends.smtp.EmailBackend' or not str(settings.DEFAULT_FROM_EMAIL or '').strip():
            raise CommandError('Backend SMTP production atau pengirim belum terkonfirmasi.')
        try:base=allowed_base(opts['base_url'])
        except ValueError as exc:raise CommandError(str(exc)) from exc
        ids=list(BookApprovalMail.objects.filter(state='pending').values_list('pk',flat=True)[:opts['limit']])
        counts=Counter()
        for pk in ids:
            state=dispatch_one(pk,base);counts[state]+=1
            if state=='unconfirmed':break
        self.stdout.write(f'ATTEMPT RESULTS: {dict(counts)}')
        if counts['unconfirmed']:raise CommandError('SMTP belum terkonfirmasi. Antrean dihentikan; cek gateway.')
