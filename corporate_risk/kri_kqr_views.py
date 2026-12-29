"""Local draft review and revision. No approval, EWS, or BA mutation."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import json
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.http import HttpResponseBadRequest, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from . import kri_manual as manual
from .kri_quality import severity_checks, groups

D=manual.Draft
BASE="admin/corporate_risk/corporatekridraft/"
MUTABLE=("category","indicator","green","yellow","red","frequency","pic","evidence")
META={"classification":"classification_note","unit":"target_unit","method":"measurement_method","target":"target","notes":"notes"}

def route(admin,name,*args):
    return reverse(admin.admin_site.name+":corporate_risk_corporatekridraft_"+name,args=args)

def ctx(admin,request,**kwargs):
    return dict(admin.admin_site.each_context(request),opts=D._meta,
                back=route(admin,"changelist"),quality_url=route(admin,"kqr"),**kwargs)

def scoped(admin=None,request=None):
    qs=admin.get_queryset(request) if admin is not None else D.objects.all()
    return qs.filter(risk__in=manual.risks()).select_related("risk__summary")

def examine(row,admin=None,request=None):
    return severity_checks(row, scoped(admin,request).filter(risk_id=row.risk_id))

def snapshot(row):
    n=row.source_notes or {}
    return dict(**{k:getattr(row,k) for k in MUTABLE},
                **{v:n.get(v) for v in META.values()},weight_pct=n.get("weight_pct"),
                weight_exact=n.get("weight_exact"))

def token(row):
    data=dict(risk=row.risk_id,code=row.code,proposer=row.proposer,domain=row.domain,
              revision=row.revision,status=row.status,source_notes=row.source_notes,
              source_sha256=row.source_sha256,source_file=row.source_file,source_page=row.source_page,
              review_notes=row.review_notes,editable=snapshot(row))
    return hashlib.sha256(json.dumps(data,sort_keys=True,default=str,ensure_ascii=False).encode()).hexdigest()

class EditForm(manual.ManualKRIForm):
    reason=forms.CharField(label="Alasan perubahan",max_length=1000,widget=forms.Textarea(attrs={"rows":2}))
    token=forms.CharField(widget=forms.HiddenInput,max_length=64)
    weight=forms.DecimalField(label="Bobot (%)",min_value=0,max_value=100,max_digits=40,decimal_places=30)
    def __init__(self,row,*args,**kwargs):
        self.row=row
        n=row.source_notes or {}
        initial={k:getattr(row,k) for k in manual.FIELDS}
        initial.update(risk=row.risk_id,token=token(row),weight=n.get("weight_pct"))
        initial.update({k:n.get(v) for k,v in META.items()})
        cls=str(initial.get("classification") or "").lower()
        initial["classification"]="Leading" if cls.startswith("leading") else "Lagging" if cls.startswith("lagging") else ""
        super().__init__(*args,initial=initial,**kwargs)
        from . import kri_takeout_state as take
        approval,_=take.approval(row)
        if approval:
            self.fields["weight"].disabled=True
            self.fields["weight"].required=False
            self.initial["weight"]=None
            self.fields["weight"].help_text="Bobot sumber: "+str(take.source(row))+"; bobot efektif: "+str(take.effective(row))+". Diatur melalui persetujuan kelompok MRK."
        self.fields["code"]=forms.CharField(label="Kode KRI",max_length=80,disabled=True)
        self.fields["proposer"].choices=list(self.fields["proposer"].choices)+[(row.proposer,row.proposer)] if row.proposer not in dict(self.fields["proposer"].choices) else self.fields["proposer"].choices
        self.fields["frequency"].choices=list(self.fields["frequency"].choices)+[(row.frequency,row.frequency)] if row.frequency not in dict(self.fields["frequency"].choices) else self.fields["frequency"].choices
        for k in ("risk","proposer","domain","revision"):
            self.fields[k].disabled=True
    def clean_code(self):
        return self.row.code
    def clean(self):
        d=forms.Form.clean(self)
        raw=[d.get(k) for k in ("green","yellow","red")]
        if all(raw) and len({" ".join(x.casefold().split()) for x in raw})!=3:
            self.add_error("yellow","Ketiga ambang harus berbeda.")
        if d.get("token")!=token(self.row):
            self.add_error(None,"Draft berubah. Muat ulang halaman sebelum melanjutkan.")
        return d

def candidate(row,d):
    obj=deepcopy(row)
    n=deepcopy(row.source_notes or {})
    for k in MUTABLE:
        setattr(obj,k,d[k])
    for k,v in META.items():
        n[v]=d[k]
    try: same=(d["weight"] is None and n.get("weight_pct") in (None,"")) or Decimal(str(n.get("weight_pct")))==d["weight"]
    except InvalidOperation: same=False
    if not same and d["weight"] is not None:
        n["weight_pct"]=format(d["weight"],"f")
        n.pop("weight_exact",None)
    obj.source_notes=n
    return obj

def revised(row,d,user):
    obj=candidate(row,d)
    before,after=snapshot(row),snapshot(obj)
    if before==after:return None
    n=obj.source_notes
    rev=int(n.get("draft_revision",0))+1
    history=list(n.get("draft_history",[]))
    history.append(dict(revision=rev,actor=user.get_username(),actor_id=user.pk,
                        at=timezone.now().isoformat(),reason=d["reason"],
                        changes=[dict(field=k,before=before[k],after=after[k]) for k in before if before[k]!=after[k]]))
    n["draft_revision"]=rev
    n["draft_history"]=history
    return obj

def authorize(admin,request):
    if not request.user.is_active or not admin.has_view_permission(request):
        raise PermissionDenied

def dashboard(admin,request):
    from .kri_readiness_views import dashboard as readiness_dashboard
    return readiness_dashboard(admin,request)

def detail(admin,request,pk):
    from . import kri_workflow
    authorize(admin,request)
    if request.method!="GET":return HttpResponseNotAllowed(["GET"])
    r=get_object_or_404(scoped(admin,request),pk=pk)
    locked=r.agreement_items.exists()
    return render(request,BASE+"quality_detail.html",ctx(admin,request,title="Review KRI — "+r.code,row=r,
                  quality=examine(r,admin,request),locked=locked,can_edit=manual.permitted(admin,request) and kri_workflow.can_edit(r),workflow_status=kri_workflow.status(r),workflow_detail_url=route(admin,"workflow_detail",r.pk),
                  edit_url=route(admin,"edit_draft",r.pk),lab_url=route(admin,"lab",r.pk),assistant_url=route(admin,"assistant",r.pk),history=reversed((r.source_notes or {}).get("draft_history",[]))))

def edit(admin,request,pk):
    from . import kri_workflow
    if not manual.permitted(admin,request):raise PermissionDenied
    if request.method not in ("GET","POST"):return HttpResponseNotAllowed(["GET","POST"])
    row=get_object_or_404(scoped(admin,request),pk=pk)
    if not kri_workflow.can_edit(row):
        messages.warning(request,"KRI sedang diajukan, diverifikasi, atau terikat BA. Kembalikan melalui workflow sebelum revisi.")
        return redirect(route(admin,"kqr_detail",pk))
    form=EditForm(row,request.POST if request.method=="POST" else None)
    from .kri_recommendation_preview import recommendations,prefill
    suggestions=recommendations(row,form,META)
    recommend_loaded=bool(request.method=="GET" and request.GET.get("recommend")=="1")
    if recommend_loaded:
        prefill(form,suggestions)
    quality=None
    if request.method=="POST" and form.is_valid():
        d=form.cleaned_data
        if request.POST.get("action")=="review":
            quality=examine(candidate(row,d))
        elif request.POST.get("action")=="save":
            try:
                with transaction.atomic():
                    current=scoped().select_for_update().get(pk=pk)
                    if not kri_workflow.can_edit(current) or token(current)!=d["token"]:
                        raise ValidationError("Draft berubah atau sudah terikat BA. Muat ulang halaman.")
                    from . import kri_takeout_state as take
                    approval,_=take.approval(current)
                    if approval:
                        # Disabled field is never allowed to replace source, even if source is malformed.
                        d["weight"]=None
                    obj=revised(current,d,request.user)
                    if obj is not None:
                        obj.full_clean()
                        obj.save(update_fields=[*MUTABLE,"source_notes"])
            except (DatabaseError,ValidationError) as exc:
                form.add_error(None,"Revisi tidak disimpan. "+("; ".join(exc.messages) if isinstance(exc,ValidationError) else "Database sibuk, coba lagi."))
            else:
                messages.success(request,"Revisi draft tersimpan." if obj is not None else "Tidak ada perubahan.")
                return redirect(route(admin,"kqr_detail",pk))
        else:return HttpResponseBadRequest("Aksi tidak valid.")
    return render(request,BASE+"manual.html",ctx(admin,request,title="Revisi Draft KRI — "+row.code,
                  editing=True,form=form,quality=quality,
                  suggestions=suggestions,recommend_loaded=recommend_loaded))
