"""Read-only KRI laboratory for saved 2027 drafts."""
import hashlib,json
from django import forms
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseBadRequest, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404,render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from . import kri_kqr_views as kqr
from .kri_simulator import simulate,SimError,unit_key
from .kri_ai_review import facts,generate,ReviewError

class SimForm(forms.Form):
    unit=forms.CharField(label="Satuan simulasi",max_length=40,help_text="Konfirmasi sesuai indikator; tidak mengubah satuan sumber.")
    mode=forms.ChoiceField(label="Tipe nilai",choices=[("continuous","Kontinu (desimal)"),("integer","Bilangan bulat")])
    domain_min=forms.CharField(label="Nilai minimum domain",max_length=24)
    domain_max=forms.CharField(label="Nilai maksimum domain",max_length=24)
    green=forms.CharField(label="Aman",max_length=500)
    yellow=forms.CharField(label="Hati-hati",max_length=500)
    red=forms.CharField(label="Bahaya",max_length=500)
    samples=forms.CharField(label="Nilai simulasi / historis (opsional)",required=False,max_length=12000,
        widget=forms.Textarea(attrs={"rows":6,"placeholder":"85\n90\n2027-01;89,5"}),help_text="Satu nilai per baris, atau label;nilai. Maksimum 100 nilai. Tidak tersimpan sebagai realisasi.")

def initial(row):
    n=row.source_notes or {}
    u=n.get("target_unit") or ""
    # Infer percent only if source does not declare a unit; user must confirm.
    if not u and all("%" in str(getattr(row,k)) for k in ("green","yellow","red")):u="%"
    return dict(unit=u,mode="continuous",domain_min="0" if unit_key(u)=="%" else "",
                domain_max="100" if unit_key(u)=="%" else "",
                green=row.green,yellow=row.yellow,red=row.red)

def consent_token(row):
    data=json.dumps([kqr.token(row),facts(row)],sort_keys=True,ensure_ascii=False).encode()
    return hashlib.sha256(data).hexdigest()

def run_sim(form):
    d=form.cleaned_data
    return simulate([d["green"],d["yellow"],d["red"]],d["unit"],d["domain_min"],d["domain_max"],d["mode"],d["samples"])

def lab(admin,request,pk):
    kqr.authorize(admin,request)
    if request.method not in ("GET","POST"):return HttpResponseNotAllowed(["GET","POST"])
    request.current_app=admin.admin_site.name
    row=get_object_or_404(kqr.scoped(admin,request),pk=pk)
    # Superuser only for external calls; read/simulate uses normal admin view scope.
    can_ai=bool(request.user.is_active and request.user.is_superuser)
    action=request.POST.get("action") if request.method=="POST" else None
    if request.method=="POST" and action not in ("simulate","ai"):return HttpResponseBadRequest("Aksi tidak dikenal.")
    form=SimForm(request.POST if action=="simulate" else None,initial=initial(row))
    result=review=error=None
    when=None
    payload=facts(row)
    if action=="simulate" and form.is_valid():
        try:result=run_sim(form)
        except SimError as exc:form.add_error(None,str(exc))
    if action=="ai":
        if not can_ai:raise PermissionDenied
        if request.POST.get("consent")!="yes" or request.POST.get("token")!=consent_token(row):
            error="Persetujuan pengiriman belum diberikan atau Draft berubah. Periksa data sebelum melanjutkan."
        else:
            from risk.models import AppSetting
            config=AppSetting.objects.filter(pk=1).first()
            try:
                review=generate(config,payload)
                current=kqr.scoped(admin,request).filter(pk=pk).first()
                if current is None or kqr.token(current)!=kqr.token(row) or facts(current)!=payload:
                    review=None
                    error="Data Draft berubah saat AI bekerja. Hasil dibuang; muat ulang."
                else:when=timezone.now()
            except ReviewError as exc:error=str(exc)
    return render(request,kqr.BASE+"lab.html",kqr.ctx(admin,request,title="KRI Reviewer & Simulator — "+row.code,
        row=row,detail_url=kqr.route(admin,"kqr_detail",pk),form=form,result=result,review=review,
        ai_error=error,ai_allowed=can_ai,ai_payload=payload,review_token=consent_token(row),
        reviewed_at=when,quality=kqr.examine(row,admin,request),unit_source=(row.source_notes or {}).get("target_unit") or "Belum ditetapkan"))
