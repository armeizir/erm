"""Add/archive/restore/reorder active annexes through the existing locked transaction."""
import base64,copy
from hashlib import sha256
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet
from django.http import Http404,HttpResponseNotAllowed
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from .ordered_annex import (ANNEX_NAME,MAX_ITEMS,MAX_RECORDS,MAX_PDF,is_target,entries,order,get_item,kind,
                            display_number,native_item,clean_pdf)


class ManagedAttachmentFormSet(BaseInlineFormSet):
    def get_queryset(self):
        result=super().get_queryset()
        return result.exclude(nama=ANNEX_NAME,jenis='form') if self.instance.pk and is_target(self.instance) else result

    def clean(self):
        if self.instance.pk and is_target(self.instance):
            protected=set(str(pk) for pk in self.instance.lampiran.filter(nama=ANNEX_NAME,jenis='form').values_list('pk',flat=True))
            if self.is_bound:
                for key,value in self.data.items():
                    if key.startswith(self.prefix+'-') and key.endswith('-id') and str(value) in protected:
                        raise ValidationError('PDF Terintegrasi dikelola melalui Kelola Lampiran; tidak dapat dihapus/diganti dari berkas pendukung. Muat ulang halaman.')
            for form in self.forms:
                data=getattr(form,'cleaned_data',{})
                if data.get('nama')==ANNEX_NAME and data.get('jenis')=='form':
                    raise ValidationError('Nama PDF Terintegrasi disediakan sistem. Tambahkan isi melalui Tambah Lampiran.')
        super().clean()


def _context(self,request,obj,title,**values):
    from .ordered_annex_admin import _url
    return {**self.admin_site.each_context(request),'opts':self.model._meta,'original':obj,'title':title,
            'back_url':_url(self,'change',obj.pk),'manage_url':_url(self,'ordered_manage',obj.pk),**values}


def _response(request,template,context):
    response=TemplateResponse(request,template,context);response['Cache-Control']='private, no-store';return response


def _initial(raw,obj):
    from .ordered_annex_admin import digest
    return {'state_sha':digest(raw),'document_stamp':obj.diperbarui_pada.isoformat()}


def _commit(self,request,obj,form,data,label):
    from .ordered_annex_admin import _persist
    try:return _persist(self,request,obj.pk,form.cleaned_data['state_sha'],form.cleaned_data['document_stamp'],data,label)
    except ValidationError as exc:form.add_error(None,exc)
    except OSError:form.add_error(None,'Penyimpanan gagal; isi dan urutan sebelumnya tetap digunakan.')
    return None


def manage_view(self,request,object_id):
    from .ordered_annex_admin import _document,_state,_url,MetaForm
    if request.method not in {'GET','POST'}:return HttpResponseNotAllowed(['GET','POST'])
    obj=_document(self,request,object_id,True);_,raw,state=_state(obj);active=entries(state.data)
    fields={f'position_{row["key"]}':forms.IntegerField(label=row['title'],min_value=1,max_value=len(active)) for row in active}
    Form=type('OrderForm',(MetaForm,),fields);initial={**_initial(raw,obj),**{f'position_{r["key"]}':r['number'] for r in active}}
    form=Form(request.POST if request.method=='POST' else None,initial=initial)
    if request.method=='POST' and form.is_valid():
        positions=[form.cleaned_data[f'position_{r["key"]}'] for r in active]
        if sorted(positions)!=list(range(1,len(active)+1)):form.add_error(None,'Nomor urutan harus unik dan lengkap dari 1 sampai jumlah lampiran aktif.')
        else:
            data=copy.deepcopy(state.data);data['catalog']=[r['key'] for r in sorted(active,key=lambda r:form.cleaned_data[f'position_{r["key"]}'])]
            changed=_commit(self,request,obj,form,data,'Urutan lampiran')
            if changed is not None:
                self.message_user(request,'Urutan dan penomoran PDF diperbarui.' if changed else 'Urutan tidak berubah.',messages.SUCCESS);return redirect(request.path)
    for row in active:
        row['position_field']=form[f'position_{row["key"]}'];row['delete_url']=_url(self,'ordered_action',obj.pk,row['key'],'delete')
    all_keys=list(range(1,8))+[x['number'] for x in state.data['extra_items']]
    archived=[{'title':get_item(state.data,k)['title'],'kind':kind(state.data,k),'restore_url':_url(self,'ordered_action',obj.pk,k,'restore')} for k in all_keys if k not in order(state.data)]
    return _response(request,'admin/smt/ordered_annex_manage.html',_context(self,request,obj,'Kelola Lampiran Dokumen — Terurut',form=form,rows=active,archived=archived,add_url=_url(self,'ordered_add',obj.pk)))


def add_view(self,request,object_id):
    from .ordered_annex_admin import _document,_state,_url,MetaForm
    if request.method not in {'GET','POST'}:return HttpResponseNotAllowed(['GET','POST'])
    obj=_document(self,request,object_id,True);_,raw,state=_state(obj);data=state.data
    choices=[('', 'Pilih lampiran yang akan disalin')]+[(str(k),get_item(data,k)['title']) for k in list(range(1,8))+[x['number'] for x in data['extra_items']]]
    class AddForm(MetaForm):
        title=forms.CharField(label='Judul lampiran',max_length=160)
        mode=forms.ChoiceField(label='Sumber lampiran baru',choices=[('text','Buat teks/tabel baru'),('copy','Salin lampiran/bagan yang sudah ada'),('pdf','Unggah PDF')])
        position=forms.IntegerField(label='Posisi dalam urutan',min_value=1,max_value=len(order(data))+1)
        note=forms.CharField(label='Keterangan',required=False,max_length=1000,widget=forms.Textarea(attrs={'rows':2}))
        orientation=forms.ChoiceField(label='Orientasi teks/tabel',choices=[('portrait','Portrait'),('landscape','Landscape')])
        body=forms.CharField(label='Uraian',required=False,max_length=4000,widget=forms.Textarea(attrs={'rows':5}))
        columns=forms.CharField(label='Judul kolom tabel (satu per baris, opsional)',required=False,max_length=3000,widget=forms.Textarea(attrs={'rows':4}))
        rows=forms.IntegerField(label='Jumlah baris isi awal',min_value=0,max_value=30,initial=3,required=False)
        source=forms.ChoiceField(label='Lampiran yang disalin',choices=choices,required=False)
        pdf_file=forms.FileField(label='Berkas PDF',required=False,widget=forms.ClearableFileInput(attrs={'accept':'.pdf'}))
        def clean(self):
            values=super().clean()
            if values.get('mode')=='copy' and not values.get('source'):self.add_error('source','Pilih lampiran sumber.')
            if values.get('mode')=='pdf':
                f=values.get('pdf_file')
                if not f or not f.name.lower().endswith('.pdf') or not 0<f.size<=MAX_PDF:self.add_error('pdf_file','Pilih PDF maksimal 5 MB.')
            cols=[x.strip() for x in values.get('columns','').splitlines() if x.strip()]
            if len(cols)>12 or any(len(x)>240 for x in cols):self.add_error('columns','Maksimal 12 kolom; setiap judul maksimal 240 karakter.')
            values['column_names']=cols;return values
    form=AddForm(request.POST if request.method=='POST' else None,request.FILES if request.method=='POST' else None,
                 initial={**_initial(raw,obj),'mode':'text','position':len(order(data)) if order(data) and order(data)[-1]==7 else len(order(data))+1,'orientation':'portrait','rows':3})
    if request.method=='POST' and form.is_valid():
        try:
            if len(order(data))>=MAX_ITEMS or len(data['extra_items'])>=MAX_RECORDS-7:raise ValidationError('Batas lampiran tercapai: maksimal 50 aktif dan 100 tersimpan termasuk arsip.')
            values=form.cleaned_data;new_key=max([7]+[x['number'] for x in data['extra_items']])+1
            section={'title':values['title'],'note':values['note'],'orientation':values['orientation'],'blocks':[]}
            if values['mode']=='copy':
                source=int(values['source']);item=copy.deepcopy(native_item(obj,data) if source==7 else get_item(data,source));item['kind']='diagram' if source==7 else kind(data,source)
                if 'diagram' in item:item['diagram']['version']=1
                item['title']=values['title'];item['sections'][0]['note']=values['note']
                if len(item['sections'])==1:item['sections'][0]['title']=values['title']
            elif values['mode']=='pdf':
                raw_pdf=clean_pdf(values['pdf_file'].read(MAX_PDF+1));item={'title':values['title'],'kind':'pdf','sections':[section],'pdf':base64.b64encode(raw_pdf).decode(),'pdf_sha':sha256(raw_pdf).hexdigest()}
            else:
                section['blocks']=[{'type':'text','text':values['body']}]
                if values['column_names']:
                    cols=values['column_names'];section['blocks'].append({'type':'table','columns':cols,'widths':[1]*len(cols),'rows':[['']*len(cols) for _ in range(values['rows'] or 0)]})
                item={'title':values['title'],'kind':'content','sections':[section]}
            item['number']=new_key;changed=copy.deepcopy(data);changed['extra_items'].append(item);changed['catalog'].insert(values['position']-1,new_key)
            ok=_commit(self,request,obj,form,changed,'Tambah lampiran: '+values['title'])
            if ok is not None:
                self.message_user(request,'Lampiran ditambahkan. Nomor pada menu dan PDF mengikuti urutan baru.',messages.SUCCESS);return redirect(_url(self,'ordered_manage',obj.pk))
        except ValidationError as exc:form.add_error(None,exc)
    return _response(request,'admin/smt/ordered_annex_add.html',_context(self,request,obj,'Tambah Lampiran',form=form))


def action_view(self,request,object_id,number,action):
    from .ordered_annex_admin import _document,_state,_url,MetaForm
    if request.method not in {'GET','POST'}:return HttpResponseNotAllowed(['GET','POST'])
    if action not in {'delete','restore'}:raise Http404
    obj=_document(self,request,object_id,True);_,raw,state=_state(obj)
    try:item=get_item(state.data,number)
    except ValidationError as exc:raise Http404 from exc
    active=number in order(state.data)
    if active!=(action=='delete'):raise Http404
    class ActionForm(MetaForm):
        confirm=forms.BooleanField(label='Saya menyetujui perubahan lampiran ini.')
        position=forms.IntegerField(label='Posisi setelah dipulihkan',min_value=1,max_value=len(order(state.data))+1,required=action=='restore')
    form=ActionForm(request.POST if request.method=='POST' else None,initial={**_initial(raw,obj),'position':len(order(state.data))+1})
    if action=='delete':form.fields['position'].widget=forms.HiddenInput()
    if request.method=='POST' and form.is_valid():
        data=copy.deepcopy(state.data)
        if action=='delete':data['catalog'].remove(number)
        elif len(order(data))>=MAX_ITEMS:form.add_error(None,'Maksimal 50 lampiran aktif.')
        else:data['catalog'].insert(form.cleaned_data['position']-1,number)
        if not form.errors:
            ok=_commit(self,request,obj,form,data,('Hapus dari urutan: ' if action=='delete' else 'Pulihkan lampiran: ')+item['title'])
            if ok is not None:
                self.message_user(request,'Lampiran dikeluarkan dari menu/PDF dan disimpan di arsip.' if action=='delete' else 'Lampiran dipulihkan ke urutan aktif.',messages.SUCCESS);return redirect(_url(self,'ordered_manage',obj.pk))
    return _response(request,'admin/smt/ordered_annex_confirm.html',_context(self,request,obj,('Hapus Lampiran' if action=='delete' else 'Pulihkan Lampiran'),form=form,item=item,action=action))


def meta_view(self,request,object_id,number):
    from .ordered_annex_admin import _document,_state,_url,MetaForm
    if request.method not in {'GET','POST'}:return HttpResponseNotAllowed(['GET','POST'])
    obj=_document(self,request,object_id,True);_,raw,state=_state(obj)
    try:
        shown=display_number(state.data,number);item=get_item(state.data,number);typ=kind(state.data,number)
        if typ not in {'native','pdf'}:raise Http404
    except ValidationError as exc:raise Http404 from exc
    class MetaEdit(MetaForm):
        title=forms.CharField(label='Judul lampiran',max_length=160)
        note=forms.CharField(label='Keterangan',required=False,max_length=1000,widget=forms.Textarea(attrs={'rows':3}))
        pdf_file=forms.FileField(label='Ganti berkas PDF (opsional)',required=False,widget=forms.ClearableFileInput(attrs={'accept':'.pdf'}))
        def clean_pdf_file(self):
            f=self.cleaned_data['pdf_file']
            if f and (typ!='pdf' or not f.name.lower().endswith('.pdf') or not 0<f.size<=MAX_PDF):raise ValidationError('Pilih PDF maksimal 5 MB.')
            return f
    form=MetaEdit(request.POST if request.method=='POST' else None,request.FILES if request.method=='POST' else None,initial={**_initial(raw,obj),'title':item['title'],'note':item['sections'][0]['note']})
    if typ=='native':form.fields.pop('pdf_file')
    if request.method=='POST' and form.is_valid():
        try:
            data=copy.deepcopy(state.data)
            if typ=='native':data['native_title']=form.cleaned_data['title'];data['native_note']=form.cleaned_data['note']
            else:
                target=get_item(data,number);target['title']=target['sections'][0]['title']=form.cleaned_data['title'];target['sections'][0]['note']=form.cleaned_data['note']
                if form.cleaned_data.get('pdf_file'):
                    raw_pdf=clean_pdf(form.cleaned_data['pdf_file'].read(MAX_PDF+1));target['pdf']=base64.b64encode(raw_pdf).decode();target['pdf_sha']=sha256(raw_pdf).hexdigest()
            ok=_commit(self,request,obj,form,data,f'Lampiran {shown} / judul-PDF')
            if ok is not None:self.message_user(request,'Lampiran diperbarui.',messages.SUCCESS);return redirect(_url(self,'change',obj.pk))
        except ValidationError as exc:form.add_error(None,exc)
    return _response(request,'admin/smt/ordered_annex_meta.html',_context(self,request,obj,f'Edit Lampiran {shown}',form=form))
