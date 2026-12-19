from django import forms
from django.contrib import messages
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied,ValidationError
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404,redirect
from django.db import DatabaseError
from django.urls import reverse
from django.utils import timezone
from . import kri_kqr_views as kqr,kri_workflow_views as wviews,kri_monitoring as mon,kri_monitoring_views as mv,kri_ews as bridge
from .kri_agreement_signers import unit_groups
from .kri_monitoring_models import KRIMonitorSetup as Setup
from risk.ews_models import EWSRule
from risk.ews_services import evaluate_rule,snapshot_for,EWSError

class ActivateForm(forms.Form):
    token=forms.CharField(widget=forms.HiddenInput)
    unit=forms.ModelChoiceField(label="Grup unit BPO",queryset=Group.objects.none())
    from django.contrib.auth import get_user_model
    pic=forms.ModelChoiceField(label="PIC tindak lanjut (user aktif)",queryset=get_user_model().objects.none())
    due_days=forms.IntegerField(label="Tenggat setelah persetujuan Pairing (hari)",min_value=1,max_value=365,initial=7)
    recommendation=forms.CharField(label="Arahan tindak lanjut",max_length=1500,widget=forms.Textarea(attrs={"rows":3}))
    confirm=forms.BooleanField(label="Saya mengonfirmasi penugasan, BA, domain, threshold dan aktivasi EWS.")
    def __init__(self,row,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["unit"].queryset=Group.objects.filter(pk__in=unit_groups(row.proposer))
        self.fields["pic"].queryset=bridge.recipients(row)

def detail(admin,request,pk):
    if request.method not in ("GET","POST"):return HttpResponseNotAllowed(["GET","POST"])
    row=get_object_or_404(wviews.scope(request.user),pk=pk)
    setup=Setup.objects.filter(kri=row).first()
    rule=EWSRule.objects.filter(kri_setup=setup,source=bridge.SOURCE).first() if setup else None
    error=mon.gate(row)[2] if not setup else ""
    if not setup and not error:error="MRK perlu mengonfigurasi monitoring terlebih dahulu."
    if setup:
        try:bridge.valid_config(setup)
        except ValidationError as exc:error="; ".join(exc.messages)
    can_manage=bridge.allowed(request.user)
    form=ActivateForm(row,request.POST if request.method=="POST" and request.POST.get("action")=="activate" else None,
        initial={"token":setup.subject_hash if setup else "", "unit":rule.unit_id if rule else None,"pic":rule.pic_id if rule else None,
                 "due_days":rule.due_days if rule else 7,"recommendation":rule.recommendation if rule else ""})
    if request.method=="POST":
        if not can_manage:raise PermissionDenied
        try:
            action=request.POST.get("action")
            if action=="activate":
                if not form.is_valid():raise ValidationError("Periksa isian dan konfirmasi.")
                bridge.activate(request.user,pk,form.cleaned_data)
            elif action=="disable":bridge.deactivate(request.user,pk,request.POST.get("token",""),request.POST.get("reason",""))
            elif action=="evaluate":
                if not rule or not rule.active or rule.kri_activation!=request.POST.get("token"):raise ValidationError("Aturan tidak aktif atau berubah.")
                evaluate_rule(rule.pk)
            else:raise ValidationError("Aksi tidak dikenal.")
        except (ValidationError,EWSError,DatabaseError) as exc:
            messages.error(request,"; ".join(exc.messages) if isinstance(exc,ValidationError) else "Evaluasi tidak selesai. Silakan muat ulang.")
        else:
            messages.success(request,"EWS diperbarui. Tidak ada email dikirim oleh halaman ini.")
            return redirect(kqr.route(admin,"kri_ews",pk))
    alert_links=[]
    if rule and request.user.has_perm("risk.view_ewsalert"):
        from risk.ews_admin import visible_alerts
        for a in visible_alerts(request.user).filter(rule=rule)[:30]:
            alert_links.append((a,reverse(f"{admin.admin_site.name}:risk_ewsalert_review",args=[a.pk])))
    preview=snapshot_for(rule,include_ai=False) if rule and rule.active else None
    from .kri_monitoring_core import DEMO_CONFIG
    from .kri_ews_core import mapped_level
    demo_value=request.GET.get("demo","83")[:30]
    try:
        demo_level=mapped_level(DEMO_CONFIG,demo_value)
        demo_error=""
    except ValueError as exc:
        demo_level="";demo_error=str(exc)

    return mv.render_private(request,"kri_ews.html",mv.context(admin,request,title="Integrasi EWS — "+row.code,row=row,setup=setup,rule=rule,error=error,
        can_manage=can_manage,form=form,preview=preview,alert_links=alert_links,demo_value=demo_value,demo_level=demo_level,demo_error=demo_error,back=kqr.route(admin,"monitor_detail",pk)))
