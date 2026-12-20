from django.core.management.base import BaseCommand, CommandError
from risk import mrk_wa_center as s
from risk.mrk_wa_models import MRKWhatsAppSchedule

class Command(BaseCommand):
    help='Scheduler Notification Center V3. Default dry-run; --send required for actual shipment.'
    def add_arguments(self,parser):
        parser.add_argument('--send',action='store_true')
    def handle(self,*args,**options):
        now=s.now_wib()
        due=[row.section for row in MRKWhatsAppSchedule.objects.filter(enabled=True) if s.due(row,now)]
        if not due: self.stdout.write('SKIP: tidak ada jadwal aktif pada waktu ini.'); return
        messages=s.build_messages([k for k in s.KEYS if k in due])
        if not options['send']:
            for m in messages: self.stdout.write(f"{m['section']}: {m['length']} karakter")
            self.stdout.write('PREVIEW scheduler; tidak dikirim.'); return
        results=s.send_messages(messages,s.recipient_for('official',''),'scheduled')
        for key,status in results: self.stdout.write(f'{key}: {status}')
        if any(status=='UNCONFIRMED' for _,status in results): raise CommandError('Pengiriman belum terkonfirmasi.')
