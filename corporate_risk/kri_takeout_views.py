from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404,redirect,render
from . import kri_takeout as svc,kri_takeout_state as st,kri_kqr_views as kqr,kri_workflow as wf
from .kri_workflow_views import scope
from .kri_takeout_math import distribute
from .kri_takeout_models import KRIWeightApproval

def context(admin,request,**kw):
    request.current_app=admin.admin_site.name
    return kqr.ctx(admin,request,queue_url=kqr.route(admin,"takeout"),matrix_allowed=admin.has_view_permission(request),**kw)

def queue(admin,request):
    if request.method!="GET":return HttpResponseNotAllowed(["GET"])
    rows=[r for r in scope(request.user).order_by("proposer","code") if st.proposed(r)]
    return render(request,kqr.BASE+"takeout_queue.html",context(admin,request,title="Review Keputusan Take Out KRI 2027",rows=rows))

def detail(admin,request,pk):
    if request.method not in ("GET","POST"):return HttpResponseNotAllowed(["GET","POST"])
    r=get_object_or_404(scope(request.user),pk=pk)
    if not st.proposed(r):raise PermissionDenied
    if request.method=="POST":
        try:
            svc.decide(request.user,pk,request.POST.get("action"),request.POST.get("reason"),request.POST.get("replacement"),request.POST.get("token"))
        except ValidationError as e:messages.error(request,"; ".join(e.messages))
        except DatabaseError:messages.error(request,"Database sibuk; keputusan tidak disimpan.")
        else:messages.success(request,"Keputusan take out tercatat.")
        return redirect(kqr.route(admin,"takeout_detail",pk))
    rows=st.group_rows(r)
    return render(request,kqr.BASE+"takeout_detail.html",context(admin,request,title="Review Take Out — "+r.code,row=r,
        candidates=[x for x in rows if x.pk!=pk and not st.blocked(x)],actions=svc.actions(request.user,r),
        token=svc.token(rows),events=r.takeout_events.select_related("actor","replacement"),weight_url=kqr.route(admin,"takeout_weights",pk)))

def weights(admin,request,pk):
    if request.method not in ("GET","POST"):return HttpResponseNotAllowed(["GET","POST"])
    r=get_object_or_404(scope(request.user),pk=pk)
    rows=st.group_rows(r)
    retained=[x for x in rows if not st.excluded(x)]
    pending=any(st.unresolved(x) for x in rows)
    can_approve=wf.mrk(request.user) and not pending
    mode=request.POST.get("mode","equal") if request.method=="POST" else request.GET.get("mode","equal")
    proposal={};error=""
    if request.method=="POST":
        manual={str(x.pk):request.POST.get("weight_"+str(x.pk),"") for x in retained}
        try:
            if request.POST.get("action")=="approve":
                svc.approve_weights(request.user,pk,mode,manual,request.POST.get("reason"),request.POST.get("token"),request.POST.get("confirm")=="yes",request.POST.get("preview"))
                messages.success(request,"Versi pembobotan MRK tersimpan; total 100,00%.")
                return redirect(kqr.route(admin,"takeout_weights",pk))
            if request.POST.get("action")!="simulate":raise ValidationError("Aksi tidak valid.")
            if request.POST.get("token")!=svc.token(rows):raise ValidationError("Data berubah; muat ulang.")
            proposal=distribute(retained,mode,manual)
        except (ValueError,ValidationError) as e:error=str(e)
        except DatabaseError:error="Database sibuk; perubahan tidak disimpan."
    else:
        try:proposal=distribute(retained,mode)
        except ValueError as e:error=str(e)
    a,valid=st.approval(r,rows)
    entries=[dict(row=x,source=st.source(x),effective=st.effective(x),weight=proposal.get(str(x.pk),request.POST.get("weight_"+str(x.pk),""))) for x in retained]
    return render(request,kqr.BASE+"takeout_weights.html",context(admin,request,title="Pembobotan KRI — "+r.proposer,row=r,
        entries=entries,mode=mode,pending=pending,can_approve=can_approve,token=svc.token(rows),error=error,
        preview=st.digest([svc.token(rows),mode,proposal]) if proposal else "",approval=a,valid=valid,history=KRIWeightApproval.objects.filter(group_key=st.group_key(r)).select_related("actor")))
