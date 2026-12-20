from django.contrib import messages as flash
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.management.base import CommandError
from django.db import transaction
from django.shortcuts import render, redirect
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.cache import never_cache
from risk import mrk_wa_center as service
from risk.mrk_wa_models import MRKWhatsAppSchedule, MRKWhatsAppAudit
from risk.models import WhatsAppMonitoringDelivery

SALT='prisma-mrk-wa-center-v3-preview'

@transaction.non_atomic_requests
@never_cache
@csrf_protect
@require_http_methods(['GET','POST'])
def center(request):
    from riskproject.admin_site import risk_admin_site
    if not service.can_access(request.user): raise PermissionDenied
    request.current_app=risk_admin_site.name
    section=request.GET.get('section','all')
    if request.method=='POST':
        action=request.POST.get('action')
        section=request.POST.get('section','all')
        try:
            if action=='schedule':
                if section not in service.KEYS or request.POST.get('confirm')!='yes':
                    raise CommandError('Konfirmasi perubahan jadwal diperlukan.')
                enabled=request.POST.get('enabled')=='yes'
                days=service.validate_schedule([int(x) for x in request.POST.getlist('days')],
                    int(request.POST['hour']),int(request.POST['minute']),enabled)
                MRKWhatsAppSchedule.objects.update_or_create(section=section,defaults={
                    'enabled':enabled,'weekdays':days,'hour':int(request.POST['hour']),
                    'minute':int(request.POST['minute']),'updated_by':request.user})
                flash.success(request,'Jadwal tersimpan. Scheduler server tetap harus diaktifkan terpisah.')
            elif action=='send':
                if request.POST.get('confirm')!='yes': raise CommandError('Konfirmasi pengiriman diperlukan.')
                try: payload=signing.loads(request.POST.get('preview_token',''),salt=SALT,max_age=600)
                except signing.BadSignature: raise CommandError('Preview kedaluwarsa atau tidak valid. Buat preview baru.')
                if payload.get('user')!=request.user.pk or payload.get('section')!=section:
                    raise CommandError('Preview tidak sesuai.')
                mode=request.POST.get('mode')
                recipient=service.recipient_for(mode,request.POST.get('test_target',''))
                if payload.get('target')!=service.digest(service.default_target()):
                    raise CommandError('Konfigurasi target berubah. Buat preview baru.')
                items=service.build_messages(service.sections_for(section))
                if payload.get('hash')!=service.fingerprint(items):
                    raise CommandError('Data berubah setelah preview. Periksa kembali pesan.')
                results=service.send_messages(items,recipient,mode,request.user)
                for key,status in results:
                    if status=='ACCEPTED': flash.success(request,f'{key.upper()}: diterima Fonnte (bukan bukti pesan sampai).')
                    elif status=='SKIPPED': flash.warning(request,f'{key.upper()}: dilewati; reservasi pengiriman hari ini sudah ada.')
                    else: flash.error(request,f'{key.upper()}: belum terkonfirmasi. Periksa gateway; jangan kirim ulang otomatis.')
            else: raise CommandError('Aksi tidak valid.')
        except (CommandError,ValueError,KeyError) as exc:
            flash.error(request,str(exc))
        return redirect('mrk_wa_center')
    previews=[]; token=''; error=''
    if 'preview' in request.GET:
        try:
            previews=service.build_messages(service.sections_for(section))
            token=signing.dumps({'user':request.user.pk,'section':section,'hash':service.fingerprint(previews),
                'target':service.digest(service.default_target())},salt=SALT)
        except CommandError as exc: error=str(exc)
    schedules={x.section:x for x in MRKWhatsAppSchedule.objects.all()}
    cards=[]
    for key,label in service.SECTIONS:
        obj=schedules.get(key)
        days=obj.weekdays if obj else service.DEFAULT_DAYS[key]
        cards.append({'key':key,'label':label,'enabled':bool(obj and obj.enabled),
            'hour':obj.hour if obj else 8,'minute':obj.minute if obj else 0,
            'days':[{'value':i,'name':name,'selected':i in days} for i,name in enumerate(service.DAYS)]})
    legacy=[]
    for row in WhatsAppMonitoringDelivery.objects.filter(delivery_key__startswith='mrk-digest-v2:').order_by('-sent_at')[:30]:
        legacy.append({'section':row.delivery_key.split(':')[1],'at':row.sent_at,'target':service.target_mask(row.recipient)})
    context={**risk_admin_site.each_context(request),'title':'Notifikasi WhatsApp MRK',
             'cards':cards,'previews':previews,'preview_token':token,'section':section,
             'error':error,'gateway_ready':service.gateway_ready(),'target':service.target_mask(service.default_target()),
             'history':MRKWhatsAppAudit.objects.select_related('actor')[:50],'reservations':legacy,
             'max_message':service.v2.MAX_MESSAGE,
             'sendable':bool(previews) and all(m['length']<=service.v2.MAX_MESSAGE for m in previews)}
    return render(request,'admin/risk/mrk_wa_center/index.html',context)
