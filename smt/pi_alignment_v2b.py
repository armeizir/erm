"""Read-only corporate mapping, plus an explicit scoped SMT editorial action."""
from collections import defaultdict
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import F
from django.http import Http404, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from .pi_editorial_core import clean_editorial

def corporate_allowed(user):
    from corporate_risk.kri_workflow import staff, mrk
    return (staff(user) and (user.is_superuser or mrk(user))
            and user.has_perm("risk.view_profilrisikokorporatitem")
            and user.has_perm("risk.view_profilrisikokorporatsummary")
            and user.has_perm("corporate_risk.view_corporatekridraft"))

def context(admin, request, obj, title, **extra):
    return dict(admin.admin_site.each_context(request), title=title, document=obj,
                back=reverse(f"{admin.admin_site.name}:smt_{admin.model._meta.model_name}_pi_alignment", args=[obj.pk]), **extra)

def private(response):
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response

def clean_view(admin, request, object_id):
    from .ordered_annex_admin import _document, _state, _persist, digest, MetaForm
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET","POST"])
    obj = _document(admin, request, object_id, True)
    if not admin.has_view_permission(request, obj):
        raise PermissionDenied
    class ConfirmForm(MetaForm):
        confirm = forms.BooleanField(label="Saya menyetujui penghapusan catatan editorial yang tercantum.")
    _, raw, state = _state(obj)
    data, changes = clean_editorial(state.data)
    form = ConfirmForm(request.POST if request.method == "POST" else None,
                       initial={"state_sha":digest(raw), "document_stamp":obj.diperbarui_pada.isoformat()})
    if request.method == "POST" and form.is_valid():
        try:
            changed = _persist(admin, request, obj.pk, form.cleaned_data["state_sha"], form.cleaned_data["document_stamp"],
                               data, "Pembersihan catatan editorial lampiran PI Rev.06")
        except ValidationError as exc:
            form.add_error(None, exc)
        except OSError:
            form.add_error(None, "Penyimpanan gagal. Periksa backup dan muat ulang.")
        else:
            messages.success(request, "Catatan editorial dihapus; backup tersimpan dan status Draft." if changed else "Tidak ada catatan yang cocok.")
            return redirect(request.path)
    return private(TemplateResponse(request,"admin/smt/pi_editorial_clean.html",
                    context(admin,request,obj,"Preview pembersihan catatan editorial",form=form,changes=changes)))

def route(admin, name, *args):
    return reverse(f"{admin.admin_site.name}:corporate_risk_corporatekridraft_{name}",args=args)

def display(value):
    return "Belum tercatat" if value is None or value == "" else str(value)

def corporate_view(admin, request, object_id):
    from .ordered_annex_admin import _document
    from corporate_risk import kri_manual, kri_workflow as wf, kri_workflow_views, kri_takeout_state as take, kri_monitoring as mon
    from corporate_risk.kri_monitoring_models import KRIMonitorSetup
    from risk.ews_models import EWSRule
    from risk_appetite.models import RiskAppetiteMapping, RiskAppetiteBinding
    from risk_appetite.views import versions
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    obj = _document(admin, request, object_id)
    if not corporate_allowed(request.user) or not admin.has_view_permission(request,obj):
        raise PermissionDenied
    today = timezone.localdate()
    risk_qs = kri_manual.risks()
    profiles = list(risk_qs.order_by("summary_id").values("summary_id","summary__judul","summary__status").distinct())
    selected = request.GET.get("profile","")
    if not selected and len(profiles) == 1:
        selected = str(profiles[0]["summary_id"])
    if selected and selected not in {str(p["summary_id"]) for p in profiles}:
        raise Http404
    rows, detail = [], []
    raf_allowed = request.user.has_perm("risk_appetite.view_riskappetiteversion")
    if selected:
        risks = list(risk_qs.filter(summary_id=selected).order_by("no_risiko","pk").prefetch_related("relasi_unit__unit_bisnis")[:501])
        if len(risks)>500:
            return HttpResponse("Cakupan risiko terlalu besar.",status=400)
        ids = [r.pk for r in risks]
        kri_rows = list(kri_workflow_views.scope(request.user).filter(risk_id__in=ids).prefetch_related("takeout_events").order_by("risk_id","proposer","code")[:2001])
        if len(kri_rows)>2000:
            return HttpResponse("Cakupan KRI terlalu besar.",status=400)
        configs = {s.kri_id:s for s in KRIMonitorSetup.objects.filter(kri_id__in=[r.pk for r in kri_rows])}
        ews = {e.kri_setup_id:e for e in EWSRule.objects.filter(source="kri_realization",kri_setup_id__in=[s.pk for s in configs.values()])}
        grouped = defaultdict(list)
        for r in kri_rows:
            grouped[r.risk_id].append(r)
        mappings, effective, bindings = defaultdict(set), defaultdict(set), defaultdict(int)
        if raf_allowed:
            visible = versions(request.user).filter(year=2027)
            for risk_id, version_id, status, start, end in RiskAppetiteMapping.objects.filter(risk_id__in=ids, version__in=visible).values_list("risk_id","version_id","version__status","version__start","version__end"):
                mappings[risk_id].add(version_id)
                if status == "Effective" and start <= today <= end:
                    effective[risk_id].add(version_id)
            for rid in RiskAppetiteBinding.objects.filter(mapping__risk_id__in=ids,mapping__version__in=visible,boundary__version__in=visible,boundary__version_id=F("mapping__version_id")).values_list("mapping__risk_id",flat=True):
                bindings[rid] += 1
        for risk in risks:
            indicators = grouped[risk.pk]
            owners = sorted({x.unit_bisnis.name for x in risk.relasi_unit.all() if x.role=="leader"})
            counts = dict(total=len(indicators), excluded=0, unresolved=0, ready=0, configured=0, ews=0, verified=0)
            for r in indicators:
                state = take.state(r)
                if state == "approved":
                    counts["excluded"] += 1
                elif state in ("pending","clarification"):
                    counts["unresolved"] += 1
                setup = configs.get(r.pk)
                err = take.label(r) if take.blocked(r) else (mon.current(r,setup) if setup else mon.gate(r)[2])
                latest = None
                if not err:
                    if setup:
                        counts["configured"] += 1
                        latest = next((x for x in mon.latest_attempts(setup).values() if x.state=="verified" and x.period_end<today),None)
                        if latest: counts["verified"] += 1
                    else: counts["ready"] += 1
                rule = ews.get(setup.pk) if setup else None
                ews_text = "Belum ada aturan"
                if rule:
                    ews_text = "Aktif tercatat" if rule.active else "Nonaktif"
                    if rule.active and not err: counts["ews"] += 1
                    if rule.active and err: ews_text = "Aktif tercatat; monitoring terblokir"
                n = r.source_notes or {}
                detail.append(dict(no=risk.no_risiko,code=r.code,unit=r.proposer,indicator=r.indicator,
                    measure=display(n.get("target_unit")),method=display(n.get("measurement_method")),
                    target=display(n.get("target")),frequency=r.frequency,pic=r.pic,evidence=r.evidence,green=r.green,yellow=r.yellow,red=r.red,
                    takeout=take.label(r),workflow=wf.status(r),monitor=err or ("Konfigurasi tersedia" if setup else "Siap dikonfigurasi"),
                    realized=display(latest.value if latest else None),period=display(latest.period_end if latest else None),
                    color=display(latest.status if latest else None),ews=ews_text,url=route(admin,"monitor_detail",r.pk)))
            rows.append(dict(no=risk.no_risiko,event=risk.peristiwa_risiko,owners=", ".join(owners) or "Belum tercatat",
                inheren=" / ".join(display(x) for x in (risk.kemungkinan,risk.dampak,risk.level_risiko)),
                residual=" / ".join(display(x) for x in (risk.residual_kemungkinan,risk.residual_dampak,risk.residual_level_risiko)),
                **counts,ras=f"{len(mappings[risk.pk])} versi dipetakan; {len(effective[risk.pk])} efektif hari ini; {bindings[risk.pk]} binding tercatat" if raf_allowed else "Tidak tersedia sesuai izin RAF"))
    if request.GET.get("format")=="xlsx":
        if not selected: raise Http404
        from .pi_corporate_excel import build
        fields = ("no","event","owners","inheren","residual","total","excluded","unresolved","ready","configured","verified","ews","ras")
        cols = ("No Risiko","Peristiwa Risiko","Risk Leader","Inheren K/D/L","Residual K/D/L","KRI terdaftar","Take out disetujui","Usul belum selesai","Siap konfigurasi","Monitoring valid saat ini","Ada realisasi terverifikasi","EWS aktif tercatat + monitoring valid","RAS dalam cakupan akses")
        details = ("no","code","unit","indicator","measure","method","target","frequency","pic","evidence","green","yellow","red","takeout","workflow","monitor","realized","period","color","ews")
        data = build([{"name":"3A Risiko","headers":cols,"rows":[[r[k] for k in fields] for r in rows]},
                      {"name":"3B KRI","headers":details,"rows":[[r[k] for k in details] for r in detail]}], str(today), selected)
        response=HttpResponse(data,content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"]='attachment; filename="PI-MRK02-Korporat-2027.xlsx"'
        return private(response)
    return private(TemplateResponse(request,"admin/smt/pi_corporate_monitor.html", context(admin,request,obj,
        "Kertas Kerja PI — Pemantauan Risiko Korporat 2027",profiles=profiles,selected=selected,rows=rows,detail=detail,today=today)))
