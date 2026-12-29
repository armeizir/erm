"""Scoped monitoring views. No external notifications; no EWS activation."""
from datetime import date
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied,ValidationError
from django.db import DatabaseError
from django.http import HttpResponse,HttpResponseNotAllowed,Http404
from django.shortcuts import get_object_or_404,redirect,render
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from . import kri_kqr_views as kqr,kri_workflow as wf,kri_workflow_views as wviews,kri_monitoring as service
from .kri_monitoring_models import KRIMonitorSetup as Setup,KRIRealization as Real
from .kri_monitoring_core import START,periods,frequency,due_summary,demo_rows

class SetupForm(forms.Form):
    token=forms.CharField(widget=forms.HiddenInput)
    mode=forms.ChoiceField(label="Tipe nilai",choices=[("continuous","Kontinu (desimal)"),("integer","Bilangan bulat")])
    low=forms.CharField(label="Minimum domain",max_length=30)
    high=forms.CharField(label="Maksimum domain",max_length=30)
    start_date=forms.DateField(label="Mulai periode monitoring",widget=forms.DateInput(attrs={"type":"date"}))
    grace_days=forms.IntegerField(label="Batas pelaporan (hari setelah akhir periode)",min_value=1,max_value=60)
    confirm=forms.BooleanField(label="Saya mengonfirmasi domain, frekuensi, BA, dan batas pelaporan untuk monitoring.")

class EntryForm(forms.Form):
    token=forms.CharField(widget=forms.HiddenInput)
    period_choice=forms.ChoiceField(label="Periode realisasi")
    value=forms.CharField(label="Nilai realisasi",max_length=30)
    evidence_ref=forms.CharField(label="Referensi laporan/bukti",max_length=500)
    pdf=forms.FileField(label="Lampiran PDF privat (opsional, maks. 2 MB)",required=False)
    note=forms.CharField(label="Catatan penyebab/tindakan (wajib jika Bahaya)",required=False,max_length=1500,widget=forms.Textarea(attrs={"rows":3}))
    def __init__(self,*args,choices=(),**kwargs):
        super().__init__(*args,**kwargs);self.fields["period_choice"].choices=choices

def context(admin,request,**kw):
    request.current_app=admin.admin_site.name
    return dict(admin.admin_site.each_context(request),opts=kqr.D._meta,
                monitor_url=kqr.route(admin,"monitor"),workflow_url=kqr.route(admin,"workflow"),**kw)
def render_private(request,name,ctx):
    resp=render(request,kqr.BASE+name,ctx);add_never_cache_headers(resp);return resp

def dashboard(admin,request):
    if request.method!="GET":return HttpResponseNotAllowed(["GET"])
    from . import kri_profile_scope as ps
    scoped=ps.filter_request(wviews.scope(request.user),request)
    units=sorted(set(scoped.values_list("proposer",flat=True)))
    unit=request.GET.get("unit","")
    if unit and unit not in units:raise PermissionDenied
    q=request.GET.get("q","").strip()[:100]
    from django.db.models import Q
    if unit:scoped=scoped.filter(proposer=unit)
    if q:scoped=scoped.filter(Q(code__icontains=q)|Q(indicator__icontains=q))
    rows=list(scoped.order_by("risk__no_risiko","proposer","code")[:2001])
    if len(rows)>2000:return HttpResponse("Cakupan terlalu besar.",status=400)
    from . import kri_takeout_state as take
    excluded_count=sum(take.excluded(r) for r in rows)
    rows=[r for r in rows if not take.excluded(r)]
    configs={s.kri_id:s for s in Setup.objects.filter(kri_id__in=[x.pk for x in rows])}
    from risk.ews_models import EWSRule
    ews={x.kri_setup_id:x for x in EWSRule.objects.filter(source='kri_realization',kri_setup_id__in=[s.pk for s in configs.values()])}
    items=[];stats=dict(total=len(rows),configured=0,ready=0,overdue=0,pending=0,aman=0,warning=0,danger=0,ews_active=0)
    today=timezone.localdate()
    for r in rows:
        s=configs.get(r.pk)
        err=service.current(r,s) if s else service.gate(r)[2]
        item=dict(row=r,url=kqr.route(admin,"monitor_detail",r.pk),error=err,setup=s,ews_url=kqr.route(admin,'kri_ews',r.pk),ews=ews.get(s.pk) if s else None)
        if item['ews'] and item['ews'].active and not err:stats['ews_active']+=1
        if s and not err:
            stats["configured"]+=1
            latest=service.latest_attempts(s)
            report=due_summary(s.start_date,s.config["frequency"],s.grace_days,today,{k:v.state for k,v in latest.items()})
            item.update(report);stats["overdue"]+=report["overdue"];stats["pending"]+=report["pending"]
            from .kri_ews_core import latest_closed
            closed = latest_closed(
                s.config, s.start_date, today
            )
            candidate = latest.get(closed[0]) if closed else None
            verified = (
                candidate if candidate and candidate.state == "verified"
                and candidate.status in ("Aman", "Hati-hati", "Bahaya")
                else None
            )
            item["latest"]=verified
            if verified:stats[{"Aman":"aman","Hati-hati":"warning","Bahaya":"danger"}[verified.status]]+=1
        elif not err:stats["ready"]+=1
        items.append(item)
    return render_private(request,"monitor.html",context(admin,request,title="KRI Realization & Monitoring Dashboard 2027",items=items,stats=stats,
        units=units,unit=unit,q=q,today=today,demo=demo_rows(),excluded_count=excluded_count,**ps.profile_context(request)))

def detail(admin,request,pk):
    if request.method not in ("GET","POST"):return HttpResponseNotAllowed(["GET","POST"])
    r=get_object_or_404(wviews.scope(request.user),pk=pk)
    setup=Setup.objects.filter(kri=r).first()
    error=service.current(r,setup) if setup else service.gate(r)[2]
    can_setup=not setup and not error and wf.mrk(request.user)
    can_submit=bool(setup and not error and wf.bpo(request.user,r))
    can_review=bool(setup and not error and wf.mrk(request.user))
    latest=service.latest_attempts(setup) if setup else {}
    choices=[]
    if setup:
        for a,b in periods(setup.start_date,setup.config["frequency"],timezone.localdate()):
            item=latest.get(a)
            if b<timezone.localdate() and (not item or item.state=="returned"):
                choices.append((f"{a.isoformat()}:{item.pk if item else 0}",f"{a:%d/%m/%Y} – {b:%d/%m/%Y}"))
    action=request.POST.get("action") if request.method=="POST" else ""
    unit=str((r.source_notes or {}).get("target_unit") or "")
    config_form=SetupForm(request.POST if action=="setup" else None,initial=dict(token=wf.subject(r),start_date=START,grace_days=5,low="0" if unit=="%" else "",high="100" if unit=="%" else "",mode="continuous"))
    entry_form=EntryForm(request.POST if action=="submit" else None,request.FILES if action=="submit" else None,choices=choices,initial=dict(token=setup.subject_hash if setup else ""))
    if request.method=="POST":
        try:
            if action=="setup":
                if not can_setup:raise PermissionDenied
                if config_form.is_valid():service.activate(request.user,pk,config_form.cleaned_data)
                else:raise ValidationError("Lengkapi konfigurasi.")
            elif action=="submit":
                if not can_submit:raise PermissionDenied
                if not entry_form.is_valid():raise ValidationError("Lengkapi realisasi dan periode yang tersedia.")
                d=entry_form.cleaned_data;day,prev=d["period_choice"].split(":");d.update(day=date.fromisoformat(day),previous=int(prev))
                f=d.get("pdf")
                if f and f.size>2*1024*1024:raise ValidationError("PDF maksimal 2 MB.")
                service.submit(request.user,pk,d,f.read() if f else b"")
            elif action in ("verify","return"):
                if not can_review:raise PermissionDenied
                real=get_object_or_404(Real,pk=request.POST.get("real_id"),setup=setup)
                service.review(request.user,pk,real.pk,action,request.POST.get("review_note",""),request.POST.get("confirm")=="yes")
            else:return HttpResponse("Aksi tidak valid.",status=400)
        except (ValidationError,ValueError) as exc:
            messages.error(request,"; ".join(exc.messages) if isinstance(exc,ValidationError) else str(exc))
        except DatabaseError:messages.error(request,"Data berubah atau database sibuk; tidak disimpan. Muat ulang.")
        else:
            messages.success(request,"Monitoring diperbarui.")
            return redirect(kqr.route(admin,"monitor_detail",pk))
    history=[]
    if setup:
        for x in Real.objects.filter(setup=setup).defer("evidence_pdf").select_related("submitted_by","reviewed_by")[:500]:
            history.append(dict(item=x,late=timezone.localtime(x.submitted_at).date()>x.deadline,download=kqr.route(admin,"monitor_evidence",pk,x.pk) if x.evidence_hash else "",can_review=can_review and x.state=="submitted" and x.submitted_by_id!=request.user.pk))
    verified=sorted([x for x in latest.values() if x.state=="verified"],key=lambda v:v.period_start)
    # Server-side polyline; values are validated numeric strings, no raw JS interpolation.
    chart=[]
    if verified:
        from decimal import Decimal
        low=Decimal(setup.config["low"].replace(",","."));high=Decimal(setup.config["high"].replace(",","."))
        recent=verified[-24:]
        chart=[dict(label=x.period_start.isoformat(),value=x.value,status=x.status,x=20+round(i*560/max(1,len(recent)-1),2),y=180-round(float((Decimal(x.value)-low)/(high-low))*150,2)) for i,x in enumerate(recent)]
    return render_private(request,"monitor_detail.html",context(admin,request,title="Monitoring — "+r.code,row=r,setup=setup,error=error,
        can_setup=can_setup,can_submit=can_submit,can_review=can_review,config_form=config_form,entry_form=entry_form,choices=choices,history=history,
        chart=chart,points=" ".join(f"{p['x']:.2f},{p['y']:.2f}" for p in chart),workflow_detail=kqr.route(admin,"workflow_detail",pk),unit=unit,ews_url=kqr.route(admin,'kri_ews',pk)))

def evidence(admin,request,pk,real_id):
    if request.method!="GET":return HttpResponseNotAllowed(["GET"])
    r=get_object_or_404(wviews.scope(request.user),pk=pk)
    x=get_object_or_404(Real,pk=real_id,setup__kri=r)
    if not x.evidence_pdf:raise Http404
    import hashlib
    data=bytes(x.evidence_pdf)
    if hashlib.sha256(data).hexdigest()!=x.evidence_hash:return HttpResponse("Integritas bukti tidak cocok.",status=409)
    response=HttpResponse(data,content_type="application/pdf")
    response["Content-Disposition"]=f'attachment; filename="KRI-evidence-{x.pk}.pdf"'
    response["X-Content-Type-Options"]="nosniff";add_never_cache_headers(response)
    return response
