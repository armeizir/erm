from django.apps import apps
from django.http import HttpResponseNotAllowed
from django.template.response import TemplateResponse
from django.urls import reverse,NoReverseMatch
from .catalog import MODULES
from .models import ModuleDocumentLink

def document_handler(site,kind):
    model_name={'PI':'ProsedurIntegrasi','IK':'InstruksiKerja'}.get(kind)
    if not model_name:return None
    try:model=apps.get_model('smt',model_name)
    except LookupError:return None
    return site._registry.get(model)

def authorized_documents(request,site):
    result={}
    # Match the registered proxy's queryset AND object permissions, then expose
    # metadata only for visible PI/IK. No fallback to unrestricted Document queries.
    for kind in ('PI','IK'):
        handler=document_handler(site,kind)
        if handler is None or not handler.has_view_or_change_permission(request):continue
        links=ModuleDocumentLink.objects.filter(active=True,document__jenis=kind).select_related('document')
        visible=handler.get_queryset(request).filter(pk__in=links.values('document_id'))
        objects={item.pk:item for item in visible if handler.has_view_or_change_permission(request,item)}
        for link in links:
            doc=objects.get(link.document_id)
            if doc is None:continue
            opts=handler.model._meta
            url=reverse(f'{site.name}:{opts.app_label}_{opts.model_name}_change',args=[doc.pk])
            result.setdefault(link.module_key,[]).append(dict(kind=kind,number=doc.nomor,title=doc.judul,
                revision=doc.revisi,status=doc.get_status_display(),effective=doc.status=='active',note=link.note,url=url))
    return result

def module_urls(request,site,item):
    result=[]
    for app_label,model_name in item['models']:
        try:model=apps.get_model(app_label,model_name)
        except LookupError:continue
        handler=site._registry.get(model)
        if handler and handler.has_view_or_change_permission(request):
            opts=model._meta
            result.append(dict(label=str(opts.verbose_name_plural),url=reverse(f'{site.name}:{opts.app_label}_{opts.model_name}_changelist')))
    if item.get('route') and result:
        try:result.insert(0,dict(label='Buka Dashboard Eksekutif',url=reverse(item['route'])))
        except NoReverseMatch:pass
    return result

def information_view(request,site):
    if request.method!='GET':return HttpResponseNotAllowed(['GET'])
    links=authorized_documents(request,site)
    modules=[dict(item,urls=module_urls(request,site,item),guides=links.get(item['key'],[])) for item in MODULES]
    lists=[]
    for kind,label in [('PI','Daftar Prosedur Integrasi'),('IK','Daftar Instruksi Kerja')]:
        handler=document_handler(site,kind)
        if handler and handler.has_view_or_change_permission(request):
            opts=handler.model._meta
            lists.append(dict(label=label,url=reverse(f'{site.name}:{opts.app_label}_{opts.model_name}_changelist')))
    context=dict(site.each_context(request),title='Tentang PRISMA',modules=modules,document_lists=lists,
        settings_url=reverse(f'{site.name}:prisma_information_moduledocumentlink_changelist') if request.user.is_superuser else None)
    response=TemplateResponse(request,'admin/prisma_information/index.html',context)
    response['Cache-Control']='private, no-store'
    return response
