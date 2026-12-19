from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from .ews_models import EWSRule, EWSAlert, EWSEvent
from .ews_services import EWSError, can_review, evaluate_rule, review_alert, update_followup

class ReviewForm(forms.Form):
    fingerprint=forms.CharField(widget=forms.HiddenInput)
    note=forms.CharField(label='Catatan pairing',required=False,widget=forms.Textarea(attrs={'rows':3}))

class FollowupForm(forms.Form):
    text=forms.CharField(label='Tindak lanjut / catatan pemeriksaan',widget=forms.Textarea(attrs={'rows':4}))
    evidence=forms.URLField(label='Tautan eviden HTTPS',required=False)
    state=forms.ChoiceField(label='Status tindak lanjut',choices=[('working','Dikerjakan'),('submitted','Ajukan pemeriksaan pairing'),('closed','Tutup (khusus pairing)')])

def visible_alerts(user):
    qs=EWSAlert.objects.select_related('rule','rule__unit','rule__pic','pairing')
    if user.is_superuser: return qs
    from .models import PenugasanUnitBisnis
    units=PenugasanUnitBisnis.objects.filter(user=user,peran='PAIRING_OFFICER',aktif=True,user__is_active=True).values('unit_bisnis_id')
    return qs.filter(Q(rule__unit_id__in=units)|Q(snapshot__pic_id=user.pk))

from .ews_fx_admin import FXPositionInline, register_fx

class EWSRuleAdmin(admin.ModelAdmin):
    inlines=(FXPositionInline,)
    list_display=('name','risk','source','unit','pic','active','last_level','last_detail','checked_at')
    list_filter=('active','last_level','source','unit')
    search_fields=('name','risk__peristiwa_risiko','unit__name','pic__username','pic__email')
    readonly_fields=('last_level','last_detail','checked_at')
    @admin.display(description='Ambang BA (eksak)')
    def threshold_ba(self,obj):
        return ' | '.join(obj.kri_setup.config['rules']) if obj.kri_setup_id else '—'
    def get_readonly_fields(self,request,obj=None):
        fields=super().get_readonly_fields(request,obj)
        return (*fields,'threshold_ba') if obj and obj.kri_setup_id else fields
    def get_fields(self,request,obj=None):
        fields=super().get_fields(request,obj)
        return [x for x in fields if x not in ('warning','critical','direction')] if obj and obj.kri_setup_id else fields
    actions=('evaluate_selected',)
    def has_module_permission(self,request): return request.user.is_active and request.user.is_superuser
    def has_view_permission(self,request,obj=None): return self.has_module_permission(request)
    def has_change_permission(self,request,obj=None):
        return self.has_module_permission(request) and not (obj and (obj.kri_setup_id or obj.source=='kri_realization'))
    def get_inline_instances(self,request,obj=None):
        if obj and (obj.kri_setup_id or obj.source=='kri_realization'):return []
        return super().get_inline_instances(request,obj)
    def formfield_for_choice_field(self,db_field,request,**kwargs):
        if db_field.name=='source':kwargs['choices']=[x for x in db_field.choices if x[0]!='kri_realization']
        return super().formfield_for_choice_field(db_field,request,**kwargs)
    def has_add_permission(self,request): return self.has_module_permission(request)
    def has_delete_permission(self,request,obj=None): return False
    @admin.action(description='Evaluasi aturan terpilih (tanpa kirim email)')
    def evaluate_selected(self,request,queryset):
        if not self.has_change_permission(request): raise PermissionDenied
        for pk in queryset.values_list('pk',flat=True): evaluate_rule(pk)
        self.message_user(request,'Evaluasi selesai. Peringatan menunggu review pairing; tidak ada email dikirim.')

class OverdueFilter(admin.SimpleListFilter):
    title='Tenggat tindak lanjut'; parameter_name='overdue'
    def lookups(self,request,model_admin): return [('yes','Terlambat'),('no','Belum terlambat')]
    def queryset(self,request,queryset):
        overdue=(Q(state='sent')|Q(state='approved',rule__source='kri_realization')) & Q(due_date__lt=timezone.localdate()) & ~Q(followup_state='closed')
        if self.value()=='yes': return queryset.filter(overdue)
        if self.value()=='no': return queryset.exclude(overdue)
        return queryset

class EWSAlertAdmin(admin.ModelAdmin):
    list_display=('id','rule','level','status_label','pairing','created_at','due_date','followup_state','review_link')
    @admin.display(description='Status review/pengiriman',ordering='state')
    def status_label(self,obj):
        if obj.rule.source=='kri_realization' and obj.state=='approved':return 'Disetujui — tindak lanjut internal'
        return obj.get_state_display()
    list_filter=('level','state','followup_state','rule__unit',OverdueFilter)
    search_fields=('rule__name',)
    actions=None
    readonly_fields=tuple(f.name for f in EWSAlert._meta.fields)
    def get_queryset(self,request): return visible_alerts(request.user)
    def has_add_permission(self,request): return False
    def has_delete_permission(self,request,obj=None): return False
    def has_view_permission(self,request,obj=None):
        allowed=request.user.has_perm('risk.view_ewsalert') or request.user.has_perm('risk.change_ewsalert')
        return allowed and (obj is None or visible_alerts(request.user).filter(pk=obj.pk).exists())
    def has_change_permission(self,request,obj=None):
        return request.user.has_perm('risk.change_ewsalert') and (obj is None or visible_alerts(request.user).filter(pk=obj.pk).exists())
    @admin.display(description='Review / tindak lanjut')
    def review_link(self,obj):
        return format_html('<a href="{}">Buka review / tindak lanjut</a>',reverse(f'{self.admin_site.name}:risk_ewsalert_review',args=[obj.pk]))
    def get_urls(self):
        return [path('<int:object_id>/review/',self.admin_site.admin_view(self.review_view),name='risk_ewsalert_review')]+super().get_urls()
    def review_view(self,request,object_id):
        alert=get_object_or_404(visible_alerts(request.user),pk=object_id)
        if not self.has_view_permission(request,alert): raise PermissionDenied
        review=ReviewForm(initial={'fingerprint':alert.fingerprint})
        followup=FollowupForm(initial={'text':alert.followup,'evidence':alert.evidence_url,'state':'working'})
        if request.method=='POST':
            if not request.user.has_perm('risk.change_ewsalert'): raise PermissionDenied
            action=request.POST.get('action')
            if action=='followup':
                followup=FollowupForm(request.POST)
                if followup.is_valid():
                    try: update_followup(alert.pk,request.user,followup.cleaned_data['text'],followup.cleaned_data['evidence'],followup.cleaned_data['state'])
                    except EWSError as exc: followup.add_error(None,str(exc))
                    else:
                        self.message_user(request,'Tindak lanjut dicatat.')
                        return redirect(request.path)
            else:
                review=ReviewForm(request.POST)
                if review.is_valid():
                    try: review_alert(alert.pk,request.user,action,review.cleaned_data['note'],review.cleaned_data['fingerprint'])
                    except EWSError as exc: review.add_error(None,str(exc))
                    else:
                        self.message_user(request,'Review dicatat. Tindak lanjut internal tersedia; email KRI terkunci.' if alert.rule.source=='kri_realization' else 'Review dicatat. Email hanya diproses jadwal setelah persetujuan.')
                        return redirect(request.path)
        context=dict(self.admin_site.each_context(request),title='Review EWS dan Tindak Lanjut',opts=self.model._meta,
            original=alert,alert=alert,snapshot=alert.snapshot,review_form=review,followup_form=followup,
            may_review=can_review(request.user,alert),may_followup=(alert.state=='sent' or (alert.rule.source=='kri_realization' and alert.state=='approved' and alert.due_date)) and request.user.has_perm('risk.change_ewsalert') and (can_review(request.user,alert) or request.user.pk==alert.snapshot.get('pic_id')),
            kri_delivery_locked=alert.rule.source=='kri_realization',events=alert.events.select_related('actor').order_by('created_at','pk'))
        return TemplateResponse(request,'admin/risk/ewsalert/review.html',context)

class EWSEventAdmin(admin.ModelAdmin):
    list_display=('alert','action','actor','created_at')
    readonly_fields=tuple(f.name for f in EWSEvent._meta.fields)
    actions=None
    def get_queryset(self,request): return super().get_queryset(request).filter(alert__in=visible_alerts(request.user))
    def has_add_permission(self,request): return False
    def has_change_permission(self,request,obj=None): return False
    def has_delete_permission(self,request,obj=None): return False

def register_ews(site):
    register_fx(site)
    for model,model_admin in ((EWSRule,EWSRuleAdmin),(EWSAlert,EWSAlertAdmin),(EWSEvent,EWSEventAdmin)):
        if not site.is_registered(model): site.register(model,model_admin)
