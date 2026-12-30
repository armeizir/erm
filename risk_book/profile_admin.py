from django.contrib import messages
from django.db import transaction
from django.db.models import F, Max
from django.http import Http404, HttpResponseNotAllowed
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path
from django.utils import timezone
from .models import BookBlock, BookSection
from .profile_blocks import SOURCES,build_rows,fingerprint
from .profile_visuals import definition as visual_definition
from .inherent_assessment import SOURCE_KEY, DEFINITION, snapshot_details
from .inherent_admin import justification_editor

def definition(key):
    return DEFINITION if key == SOURCE_KEY else visual_definition(key)

class ProfileDataMixin:
    def get_urls(self):
        return [
            path('<int:pk>/section/<int:sid>/inherent-justification/',
                self.admin_site.admin_view(
                    lambda request, pk, sid:
                        justification_editor(self, request, pk, sid)
                ),
                name='risk_book_block_justification'),
            path('<int:pk>/section/<int:sid>/source/<str:key>/',
                     self.admin_site.admin_view(self.profile_insert),
                     name='risk_book_block_source')] + super().get_urls()

    def source_context(self,book,section):
        options=[
            {'label':label,'url':self.block_url('source',book.pk,section.pk,key)}
            for key,(label,sections) in SOURCES.items() if section.code in sections
        ]
        if section.code == '2.2.2':
            options.insert(0, {
                'label':'Lengkapi Justifikasi Risiko Inheren',
                'url':self.block_url('justification',book.pk,section.pk),
            })
        return {'profile_options':options}

    def profile_insert(self,request,pk,sid,key):
        if request.method not in ('GET','POST'):
            return HttpResponseNotAllowed(['GET','POST'])
        with transaction.atomic():
            book,section=self.block_scope(request,pk,sid,request.method=='POST')
            if key not in SOURCES or section.code not in SOURCES[key][1]:
                raise Http404
            title=SOURCES[key][0]
            error=''
            digest=''
            rows=[]
            existing_meta=[
                meta for meta in section.blocks.filter(
                    is_active=True
                ).values_list('source_meta',flat=True)
                if isinstance(meta,dict) and meta.get('key')==key
            ]
            existing=bool(existing_meta)
            style_data=None
            stale=False
            try:
                rows=build_rows(book.profile,key)
                if key==SOURCE_KEY:
                    style_data=snapshot_details(book.profile,rows)
                    digest=fingerprint(book.profile,key,rows,style_data)
                    stale=any(
                        meta.get('sha256')!=digest
                        for meta in existing_meta
                    )
                else:
                    digest=fingerprint(book.profile,key,rows)
            except ValueError as e:
                error=str(e)
            if request.method=='POST':
                if existing:
                    error='Snapshot aktif sudah ada. Arsipkan snapshot lama jika ingin membuat yang baru.'
                elif not error and (request.POST.get('confirm')!='yes' or request.POST.get('fingerprint')!=digest):
                    error='Konfirmasi tidak lengkap atau sumber berubah. Periksa preview terbaru.'
                elif not error:
                    stamp=timezone.now()
                    position=section.blocks.filter(is_active=True).aggregate(p=Max('position'))['p'] or 0
                    BookBlock.objects.create(
                        section=section,kind='table',caption=title,
                        source_note=f'PRISMA — {book.profile.judul[:250]} (ID {book.profile_id})',
                        rows=rows,position=min(position+10,9999),created_by=request.user,updated_by=request.user,
                        source_meta={
                            'kind':'prisma_profile','key':key,'profile_id':book.profile_id,
                            'profile_title':book.profile.judul,'year':book.profile.tahun,
                            'sha256':digest,'captured_at':stamp.isoformat(),'row_count':len(rows)-1,
                            'definition':definition(key),
                            **(style_data or {}),
                        }
                    )
                    BookSection.objects.filter(pk=section.pk).update(
                        reviewed=False,version=F('version')+1,updated_by=request.user,updated_at=stamp)
                    messages.success(request,'Snapshot tabel disimpan ke draft; data sumber tidak diubah.')
                    return redirect(self.builder_url(pk,sid))
        ctx=dict(self.admin_site.each_context(request),title='Preview data PRISMA',book=book,section=section,
                 table_title=title,rows=rows,digest=digest,error=error,existing=existing,
                 note=definition(key),source_key=key,
                 source_meta=style_data or {},stale=stale,
                 back_url=self.builder_url(pk,sid))
        response=TemplateResponse(request,'admin/risk_book/profile_preview.html',ctx,status=409 if request.method=='POST' and error else 200)
        response['Cache-Control']='private, no-store'
        return response
