from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponse, JsonResponse, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from .models import Document, ProcessDiagram
from .diagram_service import validate_xml, EMPTY_XML, MAX_XML
from .diagram_output import normalize_png


from .drawio_config import editor_url

class ProcessDesignerMixin:
    def process_designer(self, request, object_id):
        obj = get_object_or_404(self.get_queryset(request), pk=object_id)
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        versions = ProcessDiagram.objects.filter(document=obj).order_by('-version')
        latest = versions.first()
        can_edit = obj.status in {'draft', 'review'} and self.has_change_permission(request, obj)
        if request.method == 'GET' and 'preview' in request.GET:
            key = request.GET['preview']
            item = latest if key == 'latest' else versions.filter(version=int(key)).first() if key.isascii() and key.isdigit() and len(key) < 10 else None
            if not item or not item.preview_png:
                return HttpResponse(status=404)
            response = HttpResponse(bytes(item.preview_png), content_type='image/png')
            response['X-Content-Type-Options'] = 'nosniff'
            response['Cache-Control'] = 'private, no-store'
            return response
        if request.method == 'GET' and 'download' in request.GET:
            version = get_object_or_404(versions, version=request.GET['download']) if request.GET['download'].isdigit() else None
            if version is None:
                return HttpResponse(status=404)
            response = HttpResponse(version.xml, content_type='application/octet-stream')
            response['Content-Disposition'] = f'attachment; filename="diagram-{obj.pk}-v{version.version}.drawio"'
            response['X-Content-Type-Options'] = 'nosniff'
            response['Cache-Control'] = 'private, no-store'
            return response
        if request.method == 'POST':
            if not can_edit:
                raise PermissionDenied
            try:
                raw = request.POST.get('xml', '')
                if 'diagram_file' in request.FILES:
                    f = request.FILES['diagram_file']
                    if not f.name.lower().endswith(('.drawio', '.xml')) or f.size > MAX_XML:
                        raise ValidationError('File .drawio/.xml maksimal 1 MB.')
                    raw = f.read().decode('utf-8-sig')
                xml = validate_xml(raw)
                expected = int(request.POST.get('version', '-1'))
                with transaction.atomic():
                    current = Document.objects.select_for_update().get(pk=obj.pk)
                    if current.status not in {'draft', 'review'} or not self.has_change_permission(request, current):
                        raise PermissionDenied
                    last = ProcessDiagram.objects.filter(document=current).order_by('-version').first()
                    number = last.version if last else 0
                    if expected != number or request.POST.get('document_stamp') != current.diperbarui_pada.isoformat():
                        return JsonResponse({'error':'Dokumen atau diagram berubah. Muat ulang halaman.'}, status=409)
                    placement = request.POST.get('placement', last.placement if last else 'lampiran')
                    orientation = request.POST.get('orientation', last.orientation if last else 'auto')
                    include = request.POST.get('include_pdf', '1' if not last or last.include_pdf else '0')
                    if placement not in {'lampiran','prosedur'} or orientation not in {'auto','portrait','landscape'} or include not in {'0','1'}:
                        raise ValidationError('Pengaturan output tidak valid.')
                    regenerate = request.POST.get('regenerate_preview') == '1'
                    require_embedded = request.POST.get('preview_protocol') == 'xmlpng' or regenerate
                    if regenerate:
                        normalize = lambda value: value.replace('\r\n', '\n').replace('\r', '\n')
                        if not last or normalize(xml) != normalize(last.xml):
                            raise ValidationError('Master benar-benar berbeda. Muat ulang editor sebelum regenerasi.')
                        xml = last.xml
                        placement, orientation, include = last.placement, last.orientation, '1' if last.include_pdf else '0'
                    if require_embedded and 'preview_png' not in request.FILES:
                        raise ValidationError('Preview baru wajib tersedia.')
                    png = normalize_png(request.FILES['preview_png'], xml, require_embedded=require_embedded) if 'preview_png' in request.FILES else (bytes(last.preview_png) if last and last.xml == xml and last.preview_png else None)
                    if last and last.xml == xml and (bytes(last.preview_png) if last.preview_png else None) == png and last.placement == placement and last.orientation == orientation and last.include_pdf == (include == '1'):
                        return JsonResponse({'ok':True, 'version':number})
                    ProcessDiagram.objects.create(document=current, version=number+1, xml=xml, created_by=request.user, preview_png=png, placement=placement, orientation=orientation, include_pdf=include == '1')
                    current.status = 'draft'
                    current.verifikator_tanggal = current.pengesah_tanggal = None
                    current.save(update_fields=['status','verifikator_tanggal','pengesah_tanggal','diperbarui_pada'])
                    self.log_change(request, current, f'Process Designer: diagram versi {number+1} disimpan; verifikasi perlu diulang.')
                return JsonResponse({'ok':True,'version':number+1})
            except (ValidationError, ValueError, UnicodeError) as exc:
                return JsonResponse({'error':str(exc)}, status=400)
        if request.method != 'GET':
            return HttpResponseNotAllowed(['GET','POST'])
        url = editor_url()
        response = TemplateResponse(request,'admin/smt/process_designer.html',{
            **self.admin_site.each_context(request), 'opts':self.model._meta, 'original':obj,
            'title':'PRISMA Process Designer', 'can_edit':can_edit, 'versions':versions.defer('xml','preview_png'), 'latest':latest,
            'config':{'xml': latest.xml if latest else EMPTY_XML, 'version':latest.version if latest else 0,
                      'document_stamp':obj.diperbarui_pada.isoformat(), 'editor':url, 'can_edit':can_edit},
            'change_url':reverse(f'{self.admin_site.name}:smt_{self.model._meta.model_name}_change',args=[obj.pk])})
        response['Cache-Control'] = 'private, no-store'
        return response
