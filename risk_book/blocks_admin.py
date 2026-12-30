from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F
from django.http import Http404, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from .models import RiskProfileBook, BookSection, BookBlock
from .block_forms import BlockForm
from . import approval_service as approval

class BlocksAdminMixin:
    def get_urls(self):
        wrap=self.admin_site.admin_view
        return [
          path('<int:pk>/section/<int:sid>/block/add/<str:kind>/',wrap(self.block_edit),name='risk_book_block_add'),
          path('<int:pk>/section/<int:sid>/block/<int:bid>/edit/',wrap(self.block_edit),name='risk_book_block_edit'),
          path('<int:pk>/section/<int:sid>/block/<int:bid>/image/',wrap(self.block_image),name='risk_book_block_image'),
          path('<int:pk>/section/<int:sid>/block/<int:bid>/remove/',wrap(self.block_remove),name='risk_book_block_remove'),
        ] + super().get_urls()

    def block_url(self,name,*args):
        return reverse(self.admin_site.name+':risk_book_block_'+name,args=args)

    def block_context(self, book, section):
        return {
            'book_blocks':[{
                'block':b,
                'edit_url':self.block_url('edit',book.pk,section.pk,b.pk),
                'image_url':self.block_url('image',book.pk,section.pk,b.pk) if b.kind=='image' else '',
                'remove_url':self.block_url('remove',book.pk,section.pk,b.pk),
            } for b in section.blocks.filter(is_active=True).defer('image_data')],
            'add_table_url':self.block_url('add',book.pk,section.pk,'table'),
            'add_image_url':self.block_url('add',book.pk,section.pk,'image'),
        }

    def block_scope(self,request,pk,sid,lock=False):
        if not self.allowed(request): raise PermissionDenied
        request.current_app=self.admin_site.name
        books=RiskProfileBook.objects
        sections=BookSection.objects
        if lock:
            books=books.select_for_update()
            sections=sections.select_for_update()
        book=get_object_or_404(books,pk=pk)
        if lock: approval.assert_editable(book)
        section=get_object_or_404(sections.exclude(kind='heading'),book=book,pk=sid)
        return book,section

    def block_edit(self,request,pk,sid,bid=None,kind=None):
        if request.method not in ('GET','POST'): return HttpResponseNotAllowed(['GET','POST'])
        with transaction.atomic():
            book,section=self.block_scope(request,pk,sid,request.method=='POST')
            block=None
            if bid is not None:
                qs=BookBlock.objects
                if request.method=='POST': qs=qs.select_for_update()
                block=get_object_or_404(qs,section=section,pk=bid,is_active=True)
                if block.source_meta:
                    raise PermissionDenied("Snapshot PRISMA tidak dapat diedit langsung.")
                kind=block.kind
            if kind not in ('table','image'): raise Http404
            form=BlockForm(request.POST or None,request.FILES or None,kind=kind,block=block)
            if request.method=='POST' and form.is_valid():
                if block is None:
                    block=BookBlock(section=section,kind=kind,created_by=request.user)
                d=form.cleaned_data
                for f in ('caption','position','source_note'): setattr(block,f,d[f])
                if kind=='table': block.rows=d['table_text']
                elif d['image']: block.image_data,block.image_sha256=d['image']
                block.updated_by=request.user
                block.version+=1
                block.save()
                BookSection.objects.filter(pk=section.pk).update(reviewed=False,version=F('version')+1,updated_by=request.user,updated_at=block.updated_at)
                messages.success(request,'Blok disimpan. Review narasi bagian diperbarui kembali.')
                return redirect(self.builder_url(pk,sid))
        context=dict(self.admin_site.each_context(request),title='Edit blok tabel/gambar',book=book, section=section,form=form,kind=kind,back_url=self.builder_url(pk,sid))
        response=TemplateResponse(request,'admin/risk_book/block_edit.html',context)
        response['Cache-Control']='private, no-store'
        return response

    def block_image(self,request,pk,sid,bid):
        if request.method!='GET': return HttpResponseNotAllowed(['GET'])
        if self.allowed(request):
            _,section=self.block_scope(request,pk,sid)
        else:
            book=get_object_or_404(RiskProfileBook,pk=pk)
            if not approval.can_read(request.user,book): raise PermissionDenied
            section=get_object_or_404(BookSection,book=book,pk=sid)
        b=get_object_or_404(BookBlock,section=section,pk=bid,kind='image',is_active=True)
        if not b.image_data: raise Http404
        response=HttpResponse(bytes(b.image_data),content_type='image/png')
        response['X-Content-Type-Options']='nosniff'
        response['Cache-Control']='private, no-store'
        return response

    def block_remove(self,request,pk,sid,bid):
        if request.method!='POST': return HttpResponseNotAllowed(['POST'])
        with transaction.atomic():
            _,section=self.block_scope(request,pk,sid,True)
            b=get_object_or_404(BookBlock.objects.select_for_update(),section=section,pk=bid,is_active=True)
            if request.POST.get('confirm')!='yes' or request.POST.get('expected_version')!=str(b.version):
                return HttpResponse('Konfirmasi atau versi blok tidak sesuai.',status=409)
            b.is_active=False
            b.version+=1
            b.updated_by=request.user
            b.save(update_fields=['is_active','version','updated_by','updated_at'])
            BookSection.objects.filter(pk=section.pk).update(reviewed=False,version=F('version')+1,updated_by=request.user,updated_at=b.updated_at)
        messages.success(request,'Blok diarsipkan dari draft; data asli tidak dihapus.')
        return redirect(self.builder_url(pk,sid))
