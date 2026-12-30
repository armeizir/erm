from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from riskproject.admin_site import risk_admin_site
from .models import RiskProfileBook, BookSection
from .forms import SectionForm
from .blocks_admin import BlocksAdminMixin
from .profile_admin import ProfileDataMixin
from .preview_admin import BookPreviewMixin
from .approval_admin import BookApprovalMixin
from . import approval_service as approval

@admin.register(RiskProfileBook, site=risk_admin_site)
class RiskProfileBookAdmin(BookApprovalMixin, BookPreviewMixin, ProfileDataMixin, BlocksAdminMixin, admin.ModelAdmin):
    list_display = ("title","year","edition","profile","draft_status","progress_bar","open_builder")
    list_filter = ("year",)
    search_fields = ("title","edition","profile__judul")
    fields = ("title","year","edition","profile","created_by","created_at","updated_at")
    readonly_fields = ("created_by","created_at","updated_at")
    def allowed(self, request):
        return bool(request.user.is_active and request.user.is_staff and request.user.is_superuser)
    def has_module_permission(self,request): return self.allowed(request)
    def has_view_permission(self,request,obj=None): return self.allowed(request)
    def has_add_permission(self,request): return self.allowed(request)
    def has_change_permission(self,request,obj=None): return self.allowed(request) and (obj is None or not approval.locked(obj))
    def has_delete_permission(self,request,obj=None): return False
    def get_readonly_fields(self,request,obj=None):
        return (*self.readonly_fields,"year","edition","profile") if obj else self.readonly_fields

    def save_model(self,request,obj,form,change):
        if not self.allowed(request):
            raise PermissionDenied
        if change:
            approval.assert_editable(RiskProfileBook.objects.select_for_update().get(pk=obj.pk))
        if not change:
            obj.created_by = request.user
        super().save_model(request,obj,form,change)
        if not change:
            obj.seed_structure()

    @admin.display(description="Status")
    def draft_status(self,obj):
        r=approval.current(obj)
        return r.get_state_display() if r else "Draft"
    @admin.display(description="Progres narasi")
    def progress_bar(self,obj):
        done,total,percent = obj.progress()
        return format_html('<strong>{}%</strong> ({}/{})',percent,done,total)
    @admin.display(description="Pembuat buku")
    def open_builder(self,obj):
        return format_html('<a class="button" href="{}">Buka editor</a> <a href="{}">Preview buku</a>', self.builder_url(obj.pk), self.preview_url(obj.pk))

    def builder_url(self,pk,section=None):
        url = reverse(self.admin_site.name+":risk_book_builder",args=[pk])
        return f"{url}?section={section}" if section else url

    def get_urls(self):
        return [path("<int:pk>/builder/",self.admin_site.admin_view(self.builder),name="risk_book_builder")] + super().get_urls()

    def builder(self,request,pk):
        if not self.allowed(request):
            raise PermissionDenied
        if request.method not in ("GET","POST"):
            from django.http import HttpResponseNotAllowed
            return HttpResponseNotAllowed(["GET","POST"])
        request.current_app = self.admin_site.name
        book = get_object_or_404(RiskProfileBook,pk=pk)
        qs = book.sections.exclude(kind="heading")
        selected = request.GET.get("section") or (qs.filter(required=True).values_list("pk",flat=True).first())
        if request.method == "POST":
            selected = request.POST.get("section")
        if not str(selected).isdigit():
            from django.http import Http404
            raise Http404
        if request.method == "POST":
            with transaction.atomic():
                book = get_object_or_404(RiskProfileBook.objects.select_for_update(),pk=pk)
                approval.assert_editable(book)
                section = get_object_or_404(book.sections.select_for_update().exclude(kind="heading"),pk=selected)
                form = SectionForm(request.POST,instance=section)
                if form.is_valid():
                    row = form.save(commit=False)
                    row.version += 1
                    row.updated_by = request.user
                    row.save(update_fields=["content","source_note","reviewed","version","updated_by","updated_at"])
                    messages.success(request,"Narasi draft tersimpan.")
                    return redirect(self.builder_url(pk,section.pk))
        else:
            section = get_object_or_404(qs,pk=selected)
            form = SectionForm(instance=section)
        done,total,percent = book.progress()
        nav = [{"row":r,"url":self.builder_url(pk,r.pk),"complete":bool(r.reviewed and r.content.strip())}
               for r in book.sections.all()]
        context = dict(self.admin_site.each_context(request), title="Pembuat Buku Profil Risiko",book=book,
                       section=section,form=form,nav=nav,done=done,total=total,percent=percent,
                       register_url=reverse(self.admin_site.name+":risk_book_riskprofilebook_changelist"))
        context.update(self.block_context(book,section))
        context.update(self.source_context(book,section))
        context["preview_url"] = self.preview_url(book.pk)
        context["approval_url"] = self.approval_url(book.pk)
        context["book_locked"] = approval.locked(book)
        context["approval_state"] = self.draft_status(book)
        response = TemplateResponse(request,"admin/risk_book/builder.html",context)
        response["Cache-Control"] = "private, no-store"
        return response
