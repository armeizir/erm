from django.contrib import admin
from .ews_fx_models import EWSFXPosition,EWSFXQuote,EWSFXFeed,EWSFXAIDraft

class FXPositionInline(admin.StackedInline):
    model=EWSFXPosition
    extra=0
    max_num=1
    verbose_name_plural='Posisi USD (khusus sumber EWS kurs; isi sesudah membuat aturan nonaktif)'

class FXPositionAdmin(admin.ModelAdmin):
    list_display=('rule','budget_rate','as_of','horizon_end','ai_enabled')
    def has_module_permission(self,request):return request.user.is_active and request.user.is_superuser
    def has_view_permission(self,request,obj=None):return self.has_module_permission(request)
    def has_add_permission(self,request):return self.has_module_permission(request)
    def has_change_permission(self,request,obj=None):return self.has_module_permission(request)
    def has_delete_permission(self,request,obj=None):return False
    def formfield_for_foreignkey(self,field,request,**kwargs):
        if field.name=='rule':
            from .ews_models import EWSRule
            kwargs['queryset']=EWSRule.objects.filter(source__in=['fx_deviation','fx_impact'])
        return super().formfield_for_foreignkey(field,request,**kwargs)

class FXReadOnlyAdmin(admin.ModelAdmin):
    def get_readonly_fields(self,request,obj=None):return tuple(f.name for f in self.model._meta.fields)
    def has_module_permission(self,request):return request.user.is_active and request.user.is_superuser
    def has_view_permission(self,request,obj=None):return self.has_module_permission(request)
    def has_add_permission(self,request):return False
    def has_change_permission(self,request,obj=None):return False
    def has_delete_permission(self,request,obj=None):return False

class FXQuoteAdmin(FXReadOnlyAdmin):
    list_display=('date','rate','fetched_at')
class FXFeedAdmin(FXReadOnlyAdmin):
    list_display=('name','healthy','quote','last_attempt','detail')

def register_fx(site):
    for model,cls in ((EWSFXPosition,FXPositionAdmin),(EWSFXQuote,FXQuoteAdmin),(EWSFXFeed,FXFeedAdmin),(EWSFXAIDraft,FXReadOnlyAdmin)):
        if not site.is_registered(model):site.register(model,cls)
