from django.contrib import admin
from riskproject.admin_site import risk_admin_site
from .models import ModuleDocumentLink

@admin.register(ModuleDocumentLink,site=risk_admin_site)
class ModuleDocumentLinkAdmin(admin.ModelAdmin):
    list_display=('module_key','document','note','active','order')
    list_filter=('module_key','active','document__jenis','document__status')
    search_fields=('document__nomor','document__judul','note')
    readonly_fields=('updated_at',)
    def has_module_permission(self,request):return request.user.is_active and request.user.is_superuser
    def has_view_permission(self,request,obj=None):return self.has_module_permission(request)
    def has_add_permission(self,request):return self.has_module_permission(request)
    def has_change_permission(self,request,obj=None):return self.has_module_permission(request)
    def has_delete_permission(self,request,obj=None):return self.has_module_permission(request)
    def formfield_for_foreignkey(self,db_field,request,**kwargs):
        if db_field.name=='document':
            from smt.models import Document
            kwargs['queryset']=Document.objects.filter(jenis__in=['PI','IK']).order_by('jenis','nomor','revisi')
        return super().formfield_for_foreignkey(db_field,request,**kwargs)
    def save_model(self,request,obj,form,change):
        obj.full_clean()
        super().save_model(request,obj,form,change)
