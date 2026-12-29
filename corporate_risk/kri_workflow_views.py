"""Dedicated scoped queue for staff with explicit workflow permissions."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied,ValidationError
from django.db import DatabaseError
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404,redirect,render
from . import kri_workflow as service,kri_kqr_views as kqr
from .kri_quality import severity_checks

def context(admin,request,**kw):
    request.current_app=admin.admin_site.name
    return dict(admin.admin_site.each_context(request),opts=kqr.D._meta,
                queue_url=kqr.route(admin,"workflow"),quality_url=kqr.route(admin,"kqr"),matrix_url=kqr.route(admin,"changelist"),monitor_url=kqr.route(admin,"monitor"),
                matrix_allowed=admin.has_view_permission(request),**kw)

def scope(user):
    if not service.staff(user):raise PermissionDenied
    qs=kqr.scoped()
    if user.is_superuser or service.mrk(user):return qs
    if not user.has_perm(service.SUBMIT):raise PermissionDenied
    proposers=qs.order_by().values_list("proposer",flat=True).distinct()
    allowed=[p for p in proposers if service.member(user,p,service.SUBMIT)]
    return qs.filter(proposer__in=allowed)

def queue(admin,request):
    if request.method!="GET":return HttpResponseNotAllowed(["GET"])
    from django.core.paginator import Paginator
    from . import kri_profile_scope as ps
    qs=ps.filter_request(scope(request.user),request).order_by("risk__no_risiko","proposer","code")
    q=request.GET.get("q","").strip()[:100]
    if q:
        from django.db.models import Q
        qs=qs.filter(Q(code__icontains=q)|Q(indicator__icontains=q)|Q(proposer__icontains=q))
    page=Paginator(qs,50).get_page(request.GET.get("page"))
    rows=[dict(row=r,state=service.status(r),url=kqr.route(admin,"workflow_detail",r.pk)) for r in page]
    return render(request,kqr.BASE+"workflow.html",context(admin,request,title="Workflow Verifikasi KRI 2027",
                  rows=rows,page=page,q=q,**ps.profile_context(request)))

def detail(admin,request,pk):
    if request.method not in ("GET","POST"):return HttpResponseNotAllowed(["GET","POST"])
    r=get_object_or_404(scope(request.user),pk=pk)
    if request.method=="POST":
        try:
            service.transition(request.user,pk,request.POST.get("action"),request.POST.get("reason"),
                               request.POST.get("token"),request.POST.get("confirm")=="yes")
        except ValidationError as exc:messages.error(request,"; ".join(exc.messages))
        except DatabaseError:messages.error(request,"Database sibuk atau perubahan bertabrakan; tidak disimpan.")
        else:messages.success(request,"Status review diperbarui.")
        return redirect(kqr.route(admin,"workflow_detail",pk))
    w=service.wf_for(r)
    quality=severity_checks(r,scope(request.user).filter(risk_id=r.risk_id))
    return render(request,kqr.BASE+"workflow_detail.html",context(admin,request,title="Workflow KRI — "+r.code,
        row=r,state=service.status(r),quality=quality,actions=service.actions(request.user,r,w),
        token=service.token(r,w),events=w.events.select_related("actor")[:100] if w else [],
        review_url=kqr.route(admin,"kqr_detail",pk),editable=service.can_edit(r)))
