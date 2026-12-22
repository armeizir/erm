"""Numbered annex catalogue, content forms and separate monitoring Draw.io master."""
import base64,copy,json
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied,ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.forms import formset_factory
from django.http import Http404,HttpResponse,FileResponse,JsonResponse,HttpResponseNotAllowed
from django.shortcuts import get_object_or_404,redirect
from django.template.response import TemplateResponse
from django.urls import path,reverse
from django.utils import timezone
from .ordered_annex import (ANNEX_NAME,FINAL_TITLE,is_target,read_file,load_data,validate_data,
                            render_pdf,export_docx,export_xlsx,png_bytes,get_item,kind,display_number,entries,order,pdf_bytes)

from .ordered_annex_word import export_word
from .ordered_annex_word_admin import upload_view as word_upload_view

def digest(raw):return sha256(raw).hexdigest()
def _url(self,name,*args):return reverse(f'{self.admin_site.name}:smt_{self.model._meta.model_name}_{name}',args=args)
def _document(self,request,pk,edit=False):
    obj=get_object_or_404(self.get_queryset(request),pk=pk)
    if not is_target(obj):raise Http404('Lampiran terurut tidak tersedia untuk dokumen ini.')
    allowed=self.has_change_permission(request,obj) if edit else self.has_view_or_change_permission(request,obj)
    if not allowed or edit and obj.status not in {'draft','review'}:raise PermissionDenied
    return obj

def _attachment(obj):
    from .models import Attachment
    rows=list(Attachment.objects.filter(document=obj,nama=ANNEX_NAME,jenis='form'))
    if len(rows)!=1:raise ValidationError('PDF Terintegrasi harus tersedia tepat satu berkas.')
    return rows[0]

def _state(obj):
    attachment=_attachment(obj);raw=read_file(attachment.berkas);return attachment,raw,load_data(raw)

def _response(raw,filename,content_type):
    response=HttpResponse(raw,content_type=content_type);disposition='inline' if content_type in {'application/pdf','image/png'} else 'attachment';response['Content-Disposition']=f'{disposition}; filename="{filename}"';response['Cache-Control']='private, no-store';response['X-Content-Type-Options']='nosniff';return response

def _persist(self,request,pk,token,stamp,data,label,confirmation=None):
    from .models import Attachment,Document
    created=[]
    try:
        with transaction.atomic():
            obj=get_object_or_404(self.get_queryset(request).select_for_update(),pk=pk)
            if not is_target(obj) or not self.has_change_permission(request,obj) or obj.status not in {'draft','review'}:raise PermissionDenied
            attachment=_attachment(obj);attachment=Attachment.objects.select_for_update().get(pk=attachment.pk)
            raw=read_file(attachment.berkas)
            if digest(raw)!=token or obj.diperbarui_pada.isoformat()!=stamp:raise ValidationError('Dokumen atau lampiran telah berubah. Muat ulang halaman sebelum menyimpan.')
            previous=load_data(raw)
            validate_data(data)
            if previous.data==data:
                if confirmation is not None:confirmation.update(state_sha=digest(raw),document_stamp=obj.diperbarui_pada.isoformat())
                return False
            history=uuid4().hex;preview_doc=copy.copy(obj);preview_doc.status='draft'
            result=render_pdf(data,preview_doc,history_id=history)
            load_data(result)
            storage=attachment.berkas.storage;prefix=f'ordered_annex_history/{obj.pk}/{history}'
            old_name=attachment.berkas.name
            backup=storage.save(prefix+'/before.pdf',ContentFile(raw));created.append((storage,backup))
            if backup!=prefix+'/before.pdf':raise ValidationError('Lokasi backup tidak sesuai.')
            attachment.berkas.save('Lampiran_Terurut_Rev06.pdf',ContentFile(result),save=False);created.append((storage,attachment.berkas.name))
            receipt={'document_id':obj.pk,'attachment_id':attachment.pk,'user_id':request.user.pk,'time':timezone.now().isoformat(),'before':old_name,'after':attachment.berkas.name,'before_sha256':digest(raw),'after_sha256':digest(result),'label':label}
            name=storage.save(prefix+'/receipt.json',ContentFile(json.dumps(receipt,indent=2).encode()));created.append((storage,name))
            attachment.save(update_fields=['berkas'])
            saved_at=timezone.now()
            Document.objects.filter(pk=obj.pk).update(status='draft',verifikator_tanggal=None,pengesah_tanggal=None,diperbarui_pada=saved_at)
            self.log_change(request,obj,label+' diperbarui; status Draft dan verifikasi perlu diulang. Backup PDF disimpan.')
            if confirmation is not None:confirmation.update(state_sha=digest(result),document_stamp=saved_at.isoformat())
    except Exception:
        for storage,name in reversed(created):
            try:storage.delete(name)
            except OSError:pass
        raise
    return True


def build_catalog(self,request,obj):
    attachment,raw,state=_state(obj);rows=[];can_edit=obj.status in {'draft','review'} and self.has_change_permission(request,obj)
    for entry in entries(state.data):
        key=entry['key'];shown=entry['number'];item=get_item(state.data,key);item_kind=entry['kind'];root=_url(self,'ordered_download',obj.pk,key)
        row={**entry,'pdf_url':root+'?format=pdf','word_url':root+'?format=docx' if item_kind in {'content','diagram'} else '',
             'excel_url':root+'?format=xlsx' if item_kind=='content' else '', 'edit_url':'','parts':len(item['sections']),
             'delete_url':_url(self,'ordered_action',obj.pk,key,'delete') if can_edit else ''}
        if item_kind=='content':
            row.update(edit_url=_url(self,'ordered_edit',obj.pk,key) if can_edit else '',edit_label='Edit isi',word_upload_url=_url(self,'ordered_word_upload',obj.pk,key) if can_edit else '')
        elif item_kind=='diagram':
            designer=_url(self,'ordered_designer' if key==1 else 'ordered_item_designer',obj.pk,*(() if key==1 else (key,)))
            row.update(edit_url=designer+'?open=1' if can_edit else '',edit_label='Edit Draw.io',designer_url=designer+'?open=1',preview_url=designer+'?preview=1&state='+digest(raw)[:16],native_download=designer+'?download=1',version=item['diagram']['version'],revision=obj.revisi,orientation_label={'auto':'Otomatis','portrait':'Portrait','landscape':'Landscape'}[item['diagram']['orientation']])
        elif item_kind=='native':
            native=obj.process_diagrams.first();designer=_url(self,'process_designer',obj.pk)
            row.update(edit_url=designer if can_edit else '',edit_label='Edit Draw.io Direksi',preview_url=designer+'?preview=latest' if native and native.preview_png else '',native_download=designer+f'?download={native.version}' if native else '',version=native.version if native else None,meta_url=_url(self,'ordered_meta',obj.pk,key) if can_edit else '')
        else:
            row.update(edit_url=_url(self,'ordered_meta',obj.pk,key) if can_edit else '',edit_label='Ubah judul / PDF',source_url=root+'?format=source')
        rows.append(row)
    return rows,_url(self,'ordered_backup',obj.pk) if state.history_id else ''


class MetaForm(forms.Form):
    state_sha=forms.CharField(widget=forms.HiddenInput,min_length=64,max_length=64)
    document_stamp=forms.CharField(widget=forms.HiddenInput,max_length=100)


def content_forms(item,raw,obj,post=None):
    fields={'title':forms.CharField(label='Judul lampiran',max_length=160)}
    initial={'state_sha':digest(raw),'document_stamp':obj.diperbarui_pada.isoformat(),'title':item['title']}
    tables=[]
    for s,section in enumerate(item['sections']):
        section_label=f'Lampiran {item["number"]}'+('.'+chr(65+s) if len(item['sections'])>1 else '')
        for key,label,limit in [('title','Judul bagian',160),('note','Keterangan',1000)]:
            if key=='title' and len(item['sections'])==1:continue
            name=f's{s}_{key}';fields[name]=forms.CharField(label=f'{section_label}: {label}',required=key=='title',max_length=limit,widget=forms.Textarea(attrs={'rows':2}) if key=='note' else forms.TextInput());initial[name]=section[key]
        fields[f's{s}_orientation']=forms.ChoiceField(label=f'{section_label}: orientasi PDF',choices=[('portrait','Portrait'),('landscape','Landscape')]);initial[f's{s}_orientation']=section['orientation']
        for b,block in enumerate(section['blocks']):
            if block['type']=='text':
                name=f's{s}_b{b}_text';fields[name]=forms.CharField(label=f'{section_label}: uraian {b+1}',required=False,max_length=4000,widget=forms.Textarea(attrs={'rows':4}));initial[name]=block['text']
            else:
                for c,value in enumerate(block['columns']):
                    name=f's{s}_b{b}_c{c}';fields[name]=forms.CharField(label=f'Judul kolom {c+1}',required=False,max_length=240);initial[name]=value
                row_fields={f'c{c}':forms.CharField(required=False,max_length=1500,widget=forms.Textarea(attrs={'rows':3,'cols':18})) for c in range(len(block['columns']))}
                row_fields['keep']=forms.BooleanField(required=False,widget=forms.HiddenInput)
                RowForm=type('RowForm',(forms.Form,),row_fields)
                Factory=formset_factory(RowForm,extra=0,can_delete=('colors' not in block),min_num=len(block['rows']) if 'colors' in block else 0,validate_min=True,max_num=len(block['rows']) if 'colors' in block else 30,validate_max=True,absolute_max=120)
                rows=[{**{f'c{c}':v for c,v in enumerate(row)},'keep':True} for row in block['rows']]
                prefix=f't{s}_{b}';formset=Factory(post,initial=rows,prefix=prefix)
                tables.append({'s':s,'b':b,'prefix':prefix,'formset':formset,'cols':len(block['columns']),'fixed_rows':('colors' in block),'header_names':[f's{s}_b{b}_c{c}' for c in range(len(block['columns']))]})
    Form=type('ContentForm',(MetaForm,),fields);form=Form(post,initial=initial)
    for table in tables:table['headers']=[form[n] for n in table['header_names']]
    header_names={n for t in tables for n in t['header_names']}
    return form,tables,[f for f in form.visible_fields() if f.name not in header_names]


def edit_view(self,request,object_id,number):
    if request.method not in {'GET','POST'}:return HttpResponseNotAllowed(['GET','POST'])
    obj=_document(self,request,object_id,True)
    attachment,raw,state=_state(obj)
    try:
        shown=display_number(state.data,number);item=get_item(state.data,number)
        if kind(state.data,number)!='content':raise Http404
    except ValidationError as exc:raise Http404 from exc
    displayed=copy.deepcopy(item);displayed['number']=shown
    form,tables,text_fields=content_forms(displayed,raw,obj,request.POST if request.method=='POST' else None)
    if request.method=='POST':
        valid=form.is_valid();valid=all([t['formset'].is_valid() for t in tables]) and valid
        if valid:
            data=copy.deepcopy(state.data);target=get_item(data,number);target['title']=form.cleaned_data['title']
            for s,section in enumerate(target['sections']):
                for key in ('title','note','orientation'):section[key]=target['title'] if key=='title' and len(target['sections'])==1 else form.cleaned_data[f's{s}_{key}']
                for b,block in enumerate(section['blocks']):
                    if block['type']=='text':block['text']=form.cleaned_data[f's{s}_b{b}_text']
            for table in tables:
                block=target['sections'][table['s']]['blocks'][table['b']]
                block['columns']=[form.cleaned_data[name] for name in table['header_names']]
                block['rows']=[[f.cleaned_data[f'c{c}'] for c in range(table['cols'])] for f in table['formset'].forms if not f.cleaned_data.get('DELETE') and (f.cleaned_data.get('keep') or f.has_changed())]
            try:changed=_persist(self,request,obj.pk,form.cleaned_data['state_sha'],form.cleaned_data['document_stamp'],data,f'Lampiran {shown}')
            except ValidationError as exc:form.add_error(None,exc)
            except OSError:form.add_error(None,'Berkas gagal disimpan; data sebelumnya tetap digunakan.')
            else:
                self.message_user(request,'Perubahan disimpan. Unduh ulang PDF untuk melihat hasilnya.' if changed else 'Tidak ada perubahan.',messages.SUCCESS);return redirect(request.path)
    context={**self.admin_site.each_context(request),'opts':self.model._meta,'original':obj,'title':f'Edit Lampiran {shown} - {item["title"]}',
             'form':form,'tables':tables,'text_fields':text_fields,'back_url':_url(self,'change',obj.pk),'pdf_url':_url(self,'ordered_download',obj.pk,number)+'?format=pdf'}
    response=TemplateResponse(request,'admin/smt/ordered_annex_edit.html',context);response['Cache-Control']='private, no-store';return response


def download_view(self,request,object_id,number):
    obj=_document(self,request,object_id)
    if request.method!='GET':return HttpResponseNotAllowed(['GET'])
    attachment,raw,state=_state(obj);output_kind=request.GET.get('format','pdf')
    try:
        shown=display_number(state.data,number);item=get_item(state.data,number);item_kind=kind(state.data,number)
    except ValidationError as exc:raise Http404 from exc
    if output_kind=='pdf':result,content=render_pdf(state.data,obj,number),'application/pdf'
    elif output_kind=='source' and item_kind=='pdf':result,content=pdf_bytes(item),'application/pdf'
    elif output_kind=='docx' and item_kind in {'content','diagram'}:result,content=export_word(state.data,number),'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    elif output_kind=='xlsx' and item_kind=='content':result,content=export_xlsx(state.data,number),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    else:raise Http404
    return _response(result,f'Lampiran_{shown}_Rev06.{"pdf" if output_kind=="source" else output_kind}',content)



def backup_view(self,request,object_id):
    obj=_document(self,request,object_id,True);attachment,raw,state=_state(obj)
    if not state.history_id:raise Http404
    try:stream=attachment.berkas.storage.open(f'ordered_annex_history/{obj.pk}/{state.history_id}/before.pdf','rb')
    except OSError as exc:raise Http404 from exc
    result=FileResponse(stream,as_attachment=True,filename='Lampiran_sebelum_perubahan.pdf');result['Cache-Control']='private, no-store';return result


def designer_view(self,request,object_id,number=1):
    from .diagram_admin import editor_url
    from .diagram_service import validate_xml,MAX_XML
    from .diagram_output import normalize_png
    obj=_document(self,request,object_id);attachment,raw,state=_state(obj)
    try:
        shown=display_number(state.data,number);item=get_item(state.data,number)
        if kind(state.data,number)!='diagram':raise Http404
    except ValidationError as exc:raise Http404 from exc
    diagram=item['diagram']
    can_edit=obj.status in {'draft','review'} and self.has_change_permission(request,obj)
    if request.method=='GET' and 'preview' in request.GET:return _response(png_bytes(diagram),f'Lampiran_{shown}.png','image/png')
    if request.method=='GET' and 'download' in request.GET:return _response(diagram['xml'].encode(),f'Lampiran_{shown}.drawio','application/octet-stream')
    if request.method=='POST':
        if not can_edit:raise PermissionDenied
        try:
            action=request.POST.get('action','diagram')
            if action not in {'settings','diagram'}:raise ValidationError('Jenis penyimpanan tidak dikenali. Muat ulang halaman.')
            if int(request.POST.get('version','-1'))!=diagram['version']:raise ValidationError('Versi bagan berubah; muat ulang.')
            data=copy.deepcopy(state.data);new=get_item(data,number);new_diagram=new['diagram']
            if action=='diagram':
                xml=request.POST.get('xml','')
                if 'diagram_file' in request.FILES:
                    f=request.FILES['diagram_file']
                    if f.size>MAX_XML or not f.name.lower().endswith(('.xml','.drawio')):raise ValidationError('Gunakan file Draw.io maksimal 1 MB.')
                    xml=f.read().decode('utf-8-sig')
                xml=validate_xml(xml)
                if request.POST.get('regenerate_preview')=='1':
                    stored_xml = diagram['xml']
                    normalize = lambda value: value.replace('\r\n', '\n').replace('\r', '\n')
                    if normalize(xml) != normalize(stored_xml):
                        raise ValidationError('Master benar-benar berbeda. Muat ulang editor sebelum regenerasi.')
                    xml = stored_xml
                require_embedded=request.POST.get('preview_protocol')=='xmlpng' or request.POST.get('regenerate_preview')=='1'
                if require_embedded and 'preview_png' not in request.FILES:raise ValidationError('Preview baru wajib tersedia.')
                if 'preview_png' in request.FILES:new_diagram['png']=base64.b64encode(normalize_png(request.FILES['preview_png'],xml,require_embedded=require_embedded)).decode()
                elif xml!=diagram['xml']:raise ValidationError('XML yang berubah memerlukan preview PNG baru. Gunakan Save di editor Draw.io, atau impor XML bersama PNG-nya.')
                new_diagram['xml']=xml
            if request.POST.get('regenerate_preview')!='1':
                new_diagram['orientation']=request.POST.get('orientation',diagram['orientation'])
                new['title']=request.POST.get('title',item['title']);new['sections'][0]['title']=new['title'];new['sections'][0]['note']=request.POST.get('note',item['sections'][0]['note'])
            if new!=item:new_diagram['version']+=1
            confirmation={}
            changed=_persist(self,request,obj.pk,request.POST.get('state_sha',''),request.POST.get('document_stamp',''),data,f'Lampiran {shown} / Draw.io',confirmation=confirmation)
            return JsonResponse({'ok':True,'version':new_diagram['version'],'changed':changed,**confirmation})
        except (ValidationError,ValueError,UnicodeError) as exc:return JsonResponse({'error':' '.join(exc.messages) if isinstance(exc,ValidationError) else str(exc)},status=409 if 'muat ulang' in str(exc).lower() else 400)
        except OSError:return JsonResponse({'error':'Penyimpanan gagal; data sebelumnya tetap digunakan.'},status=400)
    if request.method!='GET':return HttpResponseNotAllowed(['GET','POST'])
    latest=SimpleNamespace(version=diagram['version'],orientation=diagram['orientation'],include_pdf=True,placement='lampiran',preview_png=True)
    context={**self.admin_site.each_context(request),'opts':self.model._meta,'original':obj,'title':f'Edit Lampiran {shown} - {item["title"]}','can_edit':can_edit,'latest':latest,'item':item,
             'config':{'xml':diagram['xml'],'version':diagram['version'],'document_stamp':obj.diperbarui_pada.isoformat(),'state_sha':digest(raw),'editor':editor_url(),'can_edit':can_edit,'label':f'Lampiran {shown} - {item["title"]}'},'number':shown,'change_url':_url(self,'change',obj.pk),'pdf_url':_url(self,'ordered_download',obj.pk,number)+'?format=pdf'}
    response=TemplateResponse(request,'admin/smt/ordered_annex_designer.html',context);response['Cache-Control']='private, no-store';return response


def install(namespace):
    from .ordered_annex_manage import manage_view,add_view,action_view,meta_view,ManagedAttachmentFormSet
    DocAdmin=namespace['DocumentAdmin'];Inline=namespace['AttachmentInline']
    if getattr(DocAdmin,'_ordered_annex_installed',False):return
    old_urls=DocAdmin.get_urls
    def get_urls(self):
        entries=[('<int:object_id>/ordered-annex/manage/',self.ordered_manage,'ordered_manage'),('<int:object_id>/ordered-annex/add/',self.ordered_add,'ordered_add'),('<int:object_id>/ordered-annex/<int:number>/action/<str:action>/',self.ordered_action,'ordered_action'),('<int:object_id>/ordered-annex/<int:number>/meta/',self.ordered_meta,'ordered_meta'),('<int:object_id>/ordered-annex/<int:number>/designer/',self.ordered_item_designer,'ordered_item_designer'),('<int:object_id>/ordered-annex/<int:number>/upload-word/',self.ordered_word_upload,'ordered_word_upload'),('<int:object_id>/ordered-annex/<int:number>/edit/',self.ordered_edit,'ordered_edit'),('<int:object_id>/ordered-annex/<int:number>/download/',self.ordered_download,'ordered_download'),('<int:object_id>/ordered-annex/monitoring-designer/',self.ordered_designer,'ordered_designer'),('<int:object_id>/ordered-annex/backup/',self.ordered_backup,'ordered_backup')]
        return [path(route,self.admin_site.admin_view(view),name=f'smt_{self.model._meta.model_name}_{name}') for route,view,name in entries]+old_urls(self)
    DocAdmin.ordered_manage=manage_view;DocAdmin.ordered_add=add_view;DocAdmin.ordered_action=action_view;DocAdmin.ordered_meta=meta_view;DocAdmin.ordered_item_designer=designer_view
    DocAdmin.get_urls=get_urls;DocAdmin.ordered_edit=edit_view;DocAdmin.ordered_download=download_view;DocAdmin.ordered_designer=designer_view;DocAdmin.ordered_backup=backup_view;DocAdmin.ordered_word_upload=word_upload_view
    old_instances=DocAdmin.get_inline_instances
    def get_inline_instances(self,request,obj=None):
        result=old_instances(self,request,obj)
        if obj and is_target(obj):
            from .models import Attachment
            for inline in result:
                if inline.model is Attachment:
                    inline.template='admin/smt/ordered_annex_inline.html';inline.formset=ManagedAttachmentFormSet
                    inline.manage_url=_url(self,'ordered_manage',obj.pk);inline.add_url=_url(self,'ordered_add',obj.pk);inline.can_manage=obj.status in {'draft','review'} and self.has_change_permission(request,obj)
                    try:inline.ordered_rows,inline.previous_url=build_catalog(self,request,obj)
                    except (ValidationError,OSError) as exc:inline.ordered_error=str(exc)
        return result
    DocAdmin.get_inline_instances=get_inline_instances
    old_download=DocAdmin.download
    def download(self,request,object_id,attachment_id):
        obj=self.get_object(request,object_id)
        if obj and is_target(obj):
            self_obj=_document(self,request,object_id)
            from .models import Attachment
            attachment=Attachment.objects.filter(document=self_obj,pk=attachment_id,nama=ANNEX_NAME,jenis='form').first()
            if attachment:return _response(render_pdf(load_data(read_file(attachment.berkas)).data,obj),'Lampiran_Terurut_Rev06.pdf','application/pdf')
        return old_download(self,request,object_id,attachment_id)
    DocAdmin.download=download;DocAdmin._ordered_annex_installed=True
