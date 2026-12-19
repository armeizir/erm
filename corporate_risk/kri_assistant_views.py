"""Read-only KRI assistant; existing editor and workflow remain authoritative."""
from django import forms
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseBadRequest,HttpResponseNotAllowed
from django.shortcuts import get_object_or_404,render
from django.utils.cache import add_never_cache_headers
from . import kri_kqr_views as kqr
from .kri_assistant import FIELDS,advise,compare,similar
from .kri_ai_review import facts,generate,ReviewError
from .kri_lab_views import consent_token

class Preview(forms.Form):
    token=forms.CharField(widget=forms.HiddenInput,max_length=64)
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        for k,label in FIELDS:
            self.fields[k]=forms.CharField(label=label,required=False,max_length=2000 if k in ("method","evidence") else 500 if k in ("green","yellow","red") else 200,widget=forms.Textarea(attrs={"rows":3}) if k in ("method","evidence") else forms.TextInput)

def assistant(admin,request,pk):
    kqr.authorize(admin,request)
    if request.method not in ("GET","POST"):return HttpResponseNotAllowed(["GET","POST"])
    request.current_app=admin.admin_site.name
    row=get_object_or_404(kqr.scoped(admin,request),pk=pk)
    peers=list(kqr.scoped(admin,request).filter(risk_id=row.risk_id)[:2001])
    if len(peers)>2000:return HttpResponseBadRequest("Cakupan review terlalu besar.")
    advice=advise(row);quality=kqr.examine(row,admin,request)
    action=request.POST.get("action") if request.method=="POST" else ""
    if request.method=="POST" and action not in ("preview","ai"):return HttpResponseBadRequest("Aksi tidak valid.")
    form=Preview(request.POST if action=="preview" else None,initial=dict(advice["initial"],token=kqr.token(row)))
    result=review=error=None
    if action=="preview" and form.is_valid():
        if form.cleaned_data["token"]!=kqr.token(row):form.add_error(None,"Draft berubah. Muat ulang sebelum membandingkan.")
        else:result=compare(row,form.cleaned_data,peers)
    payload=facts(row);can_ai=bool(request.user.is_active and request.user.is_superuser)
    if action=="ai":
        if not can_ai:raise PermissionDenied
        if request.POST.get("consent")!="yes" or request.POST.get("ai_token")!=consent_token(row):error="Persetujuan belum diberikan atau draft berubah."
        else:
            from risk.models import AppSetting
            try:
                review=generate(AppSetting.objects.filter(pk=1).first(),payload)
                current=kqr.scoped(admin,request).filter(pk=pk).first()
                if current is None or kqr.token(current)!=kqr.token(row) or facts(current)!=payload:
                    review=None;error="Draft berubah; hasil AI dibuang."
            except ReviewError as exc:error=str(exc)
    duplicates=similar(row,peers)
    for d in duplicates:d["url"]=kqr.route(admin,"assistant",d["pk"])
    response=render(request,kqr.BASE+"assistant.html",kqr.ctx(admin,request,title="PRISMA Intelligent KRI Assistant — "+row.code,
        row=row,quality=quality,advice=advice,form=form,result=result,duplicates=duplicates,
        locked=row.agreement_items.exists(),detail_url=kqr.route(admin,"kqr_detail",pk),lab_url=kqr.route(admin,"lab",pk),
        ai_allowed=can_ai,ai_payload=payload,ai_token=consent_token(row),review=review,ai_error=error))
    add_never_cache_headers(response)
    return response
