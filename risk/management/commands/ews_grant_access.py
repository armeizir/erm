from django.core.management.base import BaseCommand
from django.contrib.auth.models import Permission
from django.contrib.auth import get_user_model
from risk.models import PenugasanUnitBisnis
from risk.ews_models import EWSRule

class Command(BaseCommand):
    help='Daftar/grant izin EWS terbatas ke pairing aktif dan PIC yang dikonfigurasi. Default hanya pratinjau.'
    def add_arguments(self,parser): parser.add_argument('--apply',action='store_true')
    def handle(self,*args,**options):
        from django.conf import settings as _raf_gate_settings
        if not getattr(_raf_gate_settings, "PRISMA_LEGACY_EWS_ENABLED", False):
            from django.core.management.base import CommandError as _raf_gate_error
            raise _raf_gate_error("Legacy EWS belum diaktifkan.")
        ids=set(PenugasanUnitBisnis.objects.filter(peran='PAIRING_OFFICER',aktif=True,user__is_active=True,unit_bisnis_id__in=EWSRule.objects.values('unit_id')).values_list('user_id',flat=True))
        ids.update(EWSRule.objects.values_list('pic_id',flat=True))
        perms=Permission.objects.filter(content_type__app_label='risk',codename__in=['view_ewsalert','change_ewsalert','view_ewsevent'])
        for user in get_user_model().objects.filter(pk__in=ids,is_active=True):
            if options['apply']:
                user.user_permissions.add(*perms)
                if not user.is_staff: user.is_staff=True;user.save(update_fields=['is_staff'])
            self.stdout.write(f"User {user.pk}: {'izin EWS diberikan' if options['apply'] else 'akan diberikan izin EWS dan akses staff admin'}")
        self.stdout.write('Tidak memberi izin ubah aturan atau akses risiko lain. Tidak mengirim email.')
