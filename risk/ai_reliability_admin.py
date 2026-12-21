"""Restricted, explicit diagnostic actions in existing AppSetting admin."""
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseNotAllowed, HttpResponseBadRequest, Http404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from .services import gemini_reliability as service

class AIReliabilityMixin:
    def get_urls(self):
        return [path("<int:object_id>/gemini-diagnostics/",self.admin_site.admin_view(self.gemini_diagnostics),
                     name="risk_appsetting_gemini_diagnostics")]+super().get_urls()

    def gemini_diagnostic_link(self,obj):
        if not obj or not obj.pk:return "-"
        return format_html('<a href="{}">Diagnostik Gemini (konfigurasi tersimpan)</a>',
            reverse(f"{self.admin_site.name}:risk_appsetting_gemini_diagnostics",args=[obj.pk]))
    gemini_diagnostic_link.short_description="Test Connection / Daftar Model"

    def gemini_diagnostics(self,request,object_id):
        if request.method not in ("GET","POST"):return HttpResponseNotAllowed(["GET","POST"])
        if not (request.user.is_active and request.user.is_staff and request.user.is_superuser):
            raise PermissionDenied
        if object_id!=1:raise Http404
        obj=self.get_object(request,str(object_id))
        if obj is None:raise Http404
        if not (self.has_view_permission(request,obj) and self.has_change_permission(request,obj)):
            raise PermissionDenied
        result=err=code=None; models=None; truncated=False
        if request.method=="POST":
            action=request.POST.get("action")
            if action not in ("test","list"):return HttpResponseBadRequest("Aksi diagnostik tidak valid.")
            try:
                if action=="test":result=service.probe(obj)
                else:models,truncated=service.list_models(obj)
            except service.GeminiError as exc:err=str(exc);code=exc.code
        response=TemplateResponse(request,"admin/risk/appsetting/gemini_diagnostics.html",{
            **self.admin_site.each_context(request),"opts":self.model._meta,"title":"Diagnostik Gemini PRISMA",
            "back":reverse(f"{self.admin_site.name}:risk_appsetting_change",args=[obj.pk]),
            "active":obj.ai_aktif,"provider":obj.ai_provider,"model":obj.ai_model,
            "key_present":bool(obj.ai_api_key),"policy":service.policy(),"result":result,"error":err,"code":code,
            "models":models,"truncated":truncated})
        response["Cache-Control"]="private, no-store";response["X-Content-Type-Options"]="nosniff"
        return response
