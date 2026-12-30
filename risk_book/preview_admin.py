from django.core.exceptions import PermissionDenied
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.db import transaction
from .models import RiskProfileBook
from .book_preview import prepare_book
from .export_admin import book_export
from . import approval_service as approval

class BookPreviewMixin:
    def get_urls(self):
        return [path('<int:pk>/preview/',self.admin_site.admin_view(self.book_preview),
                     name='risk_book_preview'),
                path('<int:pk>/export/<str:fmt>/',self.admin_site.admin_view(lambda request,pk,fmt:book_export(self,request,pk,fmt)),name='risk_book_export')] + super().get_urls()

    def preview_url(self,pk):
        return reverse(self.admin_site.name+':risk_book_preview',args=[pk])

    def book_preview(self,request,pk):
        if request.method!='GET': return HttpResponseNotAllowed(['GET'])
        request.current_app=self.admin_site.name
        with transaction.atomic():
            book=get_object_or_404(RiskProfileBook.objects.select_related('profile'),pk=pk)
            if not approval.can_read(request.user,book): raise PermissionDenied
            context=prepare_book(book,lambda sid,bid:self.block_url('image',book.pk,sid,bid))
        context.update(book=book,back_url=self.builder_url(book.pk) if self.allowed(request) else self.approval_url(book.pk),
                       approval_url=self.approval_url(book.pk),
                       pdf_url=reverse(self.admin_site.name+":risk_book_export",args=[book.pk,"pdf"]),
                       docx_url=reverse(self.admin_site.name+":risk_book_export",args=[book.pk,"docx"]))
        response=TemplateResponse(request,'admin/risk_book/book_preview.html',context)
        response['Cache-Control']='private, no-store'
        response['X-Content-Type-Options']='nosniff'
        return response
