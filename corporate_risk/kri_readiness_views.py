"""Scoped read-only KRI readiness dashboard."""
from . import kri_takeout_state as take
from urllib.parse import urlencode
from collections import Counter
from django.apps import apps
from django.db import connection
from django.http import HttpResponse,HttpResponseBadRequest,HttpResponseNotAllowed
from django.shortcuts import render
from django.urls import NoReverseMatch
from . import kri_kqr_views as kqr
from .kri_quality import severity_checks
from .kri_readiness_data import STATES,summary,select,group_report,simulate_group
from .kri_agreement_models import KRIAgreementEvidence

def workflow_map(rows):
    # Optional compatibility: no schema or workflow dependency when not installed.
    try:model=apps.get_model("corporate_risk","KRIReviewWorkflow")
    except LookupError:model=None
    available=bool(model and model._meta.db_table in connection.introspection.table_names())
    workflows={w.kri_id:w for w in model.objects.filter(kri_id__in=[r.pk for r in rows])} if available else {}
    if available:from .kri_workflow import subject
    links={r.pk:list(r.agreement_items.all()) for r in rows}
    ids={x.agreement_id for v in links.values() for x in v}
    signed=set(KRIAgreementEvidence.objects.filter(agreement_id__in=ids).values_list("agreement_id",flat=True))
    states={}
    for r in rows:
        w=workflows.get(r.pk)
        if links[r.pk]:
            yes=any(x.agreement_id in signed for x in links[r.pk])
            states[r.pk]=("Bukti BA tercatat" if yes else "Pending BA") if w else ("BA historis — bukti tercatat" if yes else "BA historis — menunggu bukti")
        elif w:
            states[r.pk]="Data berubah — perlu dikembalikan" if w.state!="revision_required" and w.subject_hash!=subject(r) else w.get_state_display()
        else:states[r.pk]="Draft" if available else "Belum ada workflow"
    return available,states

def dashboard(admin,request):
    from .kri_workflow_views import scope as role_scope
    from . import kri_profile_scope as ps
    allowed_rows=ps.filter_request(role_scope(request.user),request)
    target_mode = request.GET.get("target_batch") == "1"

    unit_apply_mode = (
        not target_mode
        and request.GET.get("unit_apply") == "1"
        and request.GET.get("threshold_apply") != "1"
    )


    threshold_apply_mode = (
        not target_mode
        and request.GET.get("threshold_batch") == "1"
        and request.GET.get("threshold_apply") == "1"
    )

    methods = (
        ["GET", "POST"]
        if target_mode or threshold_apply_mode or unit_apply_mode
        else ["GET"]
    )
    if request.method not in methods:
        return HttpResponseNotAllowed(methods)
    request.current_app=admin.admin_site.name
    rows=list(allowed_rows.prefetch_related("agreement_items","takeout_events").order_by("risk__no_risiko","proposer","domain","code")[:2001])
    if len(rows)>2000:return HttpResponseBadRequest("Jumlah KRI melampaui batas review 2000.")
    from . import kri_batch_review as batch
    from . import kri_unit_apply as unit_apply
    if unit_apply_mode:
        return unit_apply.dashboard(admin, request)
    if (
        request.GET.get("bpo_readiness") == "1"
        and not target_mode
        and not threshold_apply_mode
    ):
        from .kri_bpo_readiness import dashboard as bpo_dashboard
        return bpo_dashboard(admin, request, rows)

    if target_mode:
        from .kri_target_batch import dashboard as target_dashboard
        return target_dashboard(admin, request, rows)
    if threshold_apply_mode:
        from .kri_threshold_apply import dashboard as apply_dashboard
        return apply_dashboard(admin, request)

    if request.GET.get("threshold_batch") == "1":
        from .kri_threshold_batch import dashboard as threshold_dashboard
        return threshold_dashboard(admin,request,rows)
    available,workflow=workflow_map(rows)
    all_items=[]
    for r in rows:
        q=severity_checks(r,rows)
        all_items.append(dict(row=r,quality=q,issues=[c for c in q["checks"] if c["state"]!="pass"],
            workflow=workflow[r.pk],takeout_url=kqr.route(admin,"takeout_detail",r.pk) if take.proposed(r) else "",url=kqr.route(admin,"kqr_detail" if admin.has_view_permission(request) else "workflow_detail",r.pk),assistant_url=kqr.route(admin,"assistant",r.pk) if admin.has_view_permission(request) else "",locked=bool(list(r.agreement_items.all()))))
    choices=dict(proposer=sorted({r.proposer for r in rows}),
                 risk=sorted({(str(r.risk_id),str(r.risk.no_risiko)) for r in rows},key=lambda v:(len(v[1]),v[1])),
                 domain=sorted({r.domain for r in rows}))
    issue_labels={c["key"]:c["label"] for i in all_items for c in i["quality"]["checks"]}
    f={k:request.GET.get(k,"") for k in ("proposer","risk","domain","state","issue","severity")}
    allowed=dict(proposer=choices["proposer"],risk=[p[0] for p in choices["risk"]],domain=choices["domain"],state=STATES,issue=issue_labels,severity=("block","review"))
    if any(v and v not in allowed[k] for k,v in f.items()) or f["severity"] and not f["issue"]:
        return HttpResponseBadRequest("Filter KRI tidak valid. Kembali ke dashboard.")
    base={k:f[k] for k in ("proposer","risk","domain")}
    scope=select(all_items,**base)
    active_scope=[i for i in scope if not take.excluded(i["row"])]
    items=select(active_scope,state=f["state"],issue=f["issue"],severity=f["severity"])
    report=summary(scope)
    groups=group_report(scope)
    path=kqr.route(admin,"kqr")
    def link(fragment="",**params):
        query={k:v for k,v in params.items() if v}
        profile=ps.request_profile(request)
        if profile:query['profile']=str(profile.pk)
        return path+("?" +urlencode(query) if query else "")+fragment
    for s in report["states"]:
        s["url"]=link("#worklist",**base,state=s["label"])
    for i in report["issues"]:
        i["url"]=link("#worklist",**base,issue=i["key"])
        i["block_url"]=link("#worklist",**base,issue=i["key"],severity="block")
        i["review_url"]=link("#worklist",**base,issue=i["key"],severity="review")
    for u in report["units"]:
        u["url"]=link(proposer=u["proposer"],risk=base["risk"],domain=base["domain"])
    for g in groups:
        g["governance_url"]=kqr.route(admin,"takeout_weights",next(i["row"].pk for i in scope if take.group_key(i["row"])==g["key"]))
        g["equal_url"]=link("#weight-sim",**base,sim_group=g["key"],weight_mode="equal")
        g["prop_url"]=link("#weight-sim",**base,sim_group=g["key"],weight_mode="proportional")
    sim=None;sim_error=None;sim_group=None;mode=request.GET.get("weight_mode","")
    if request.GET.get("sim_group") or mode:
        sim_group=next((g for g in groups if g["key"]==request.GET.get("sim_group")),None)
        if not sim_group:return HttpResponseBadRequest("Kelompok simulasi tidak valid.")
        try:sim=simulate_group(sim_group,mode)
        except ValueError as exc:sim_error=str(exc)
    if request.GET.get("export")=="xlsx":
        from .kri_readiness_export import export
        data=export(items,f,[i for i in scope if take.excluded(i["row"])])
        response=HttpResponse(data,content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"]='attachment; filename="PRISMA-KRI-Readiness-2027.xlsx"'
        response["Cache-Control"]="private, no-store"
        return response
    workflow_url=None
    if available:
        try:workflow_url=kqr.route(admin,"workflow")
        except NoReverseMatch:pass
    return render(request,kqr.BASE+"quality.html",kqr.ctx(admin,request,title="KRI Quality & Readiness Dashboard — 2027",
        matrix_allowed=admin.has_view_permission(request),
        threshold_batch_url=link(threshold_batch="1",**base) if batch.authorized(request.user) else "",
        target_batch_url=link(target_batch="1",**base) if batch.authorized(request.user) else "",
        bpo_readiness_url=link(bpo_readiness="1"),

        unit_apply_url=link(unit_apply="1",**base) if unit_apply.permitted(admin,request) else "",


        takeout_url=ps.profile_url(kqr.route(admin,"takeout"),request),excluded_count=sum(take.excluded(i["row"]) for i in scope),report=report,groups=groups,items=items,filtered=len(items),choices=choices,filters=f,
        issue_label=issue_labels.get(f["issue"],""),reset_url=link(),scope_url=link(**base),export_url=link(**f,export="xlsx"),
        workflow_available=available,workflow_url=ps.profile_url(workflow_url,request),workflow_counts=sorted(Counter(i["workflow"] for i in active_scope).items()),
        **ps.profile_context(request),sim=sim,sim_group=sim_group,sim_error=sim_error,sim_mode="Bobot merata" if mode=="equal" else "Proporsional terhadap sumber"))
