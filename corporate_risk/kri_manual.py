"""Append-only entry for the corporate KRI draft register."""
import hashlib
import json
import re
from django import forms
from django.contrib import messages
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from masterdata.models import OrganizationUnit, OrganizationUnitAccessGroup
from risk.models import PenugasanUnitBisnis
from .models import CorporateKRIDraft as Draft

YEAR=2027
FIELDS=("code","domain","category","indicator","green","yellow","red","frequency","pic","evidence","revision","proposer")
def unit_key(value):
    v=re.sub(r"[^A-Z0-9]+"," ",str(value or "").upper()).strip()
    v=re.sub(r"^(UB|BID|BIDANG|UNIT BISNIS) ","",v)
    return "KITRAN" if v=="KITRANS" else v

def proposer_choices():
    # Use registered BPO aliases first so new rows join the existing BA grouping.
    existing=list(Draft.objects.order_by("proposer").values_list("proposer",flat=True).distinct())
    values={v:v for v in existing if v}
    keys={unit_key(v) for v in values}
    links=OrganizationUnitAccessGroup.objects.filter(aktif=True)
    orgs=OrganizationUnit.objects.filter(pk__in=links.values_list("organization_unit_id",flat=True)).order_by("code","pk")
    for unit in orgs:
        code=str(unit.code or "").strip()
        name=str(unit.name or "").strip()
        if {unit_key(code),unit_key(name)} & keys:continue
        value=code or name
        if value and len(value)<=100:
            values[value]=f"{value} — {name}" if name and name!=value else value
            keys.update(k for k in (unit_key(code),unit_key(name)) if k)
    ids=PenugasanUnitBisnis.objects.values_list("unit_bisnis_id",flat=True)
    for g in Group.objects.filter(pk__in=ids).order_by("name"):
        if len(g.name)<=100 and unit_key(g.name) not in keys:
            values[g.name]=g.name
            keys.add(unit_key(g.name))
    return [("", "Pilih BID / UB")]+sorted(values.items(),key=lambda pair:pair[1].casefold())

def risks():
    R=Draft._meta.get_field("risk").remote_field.model
    return R.objects.filter(summary__tahun=YEAR,summary__kode_perusahaan__in=("PLNBTM","PLNBATAM"),no_risiko__isnull=False).select_related("summary").order_by("summary__judul","no_risiko","pk")

class RiskChoice(forms.ModelChoiceField):
    def label_from_instance(self,obj):
        return f"#{obj.no_risiko} — {obj.peristiwa_risiko} | {obj.summary}"

def text(label,limit=1500,required=True,rows=3):
    return forms.CharField(label=label,max_length=limit,required=required,widget=forms.Textarea(attrs={"rows":rows}))

class ManualKRIForm(forms.Form):
    risk=RiskChoice(label="Profil risiko korporat 2027 / peristiwa risiko",queryset=Draft._meta.get_field("risk").remote_field.model.objects.none(),empty_label="Pilih peristiwa risiko")
    proposer=forms.ChoiceField(label="BID / UB (BPO)")
    domain=forms.ChoiceField(label="Domain",choices=[("","Pilih domain")]+list(Draft._meta.get_field("domain").choices))
    code=forms.RegexField(label="Kode KRI",regex=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$",max_length=80,help_text="Kode unik dalam satu risiko, misalnya KEU-R01-01.")
    revision=forms.CharField(label="Revisi",max_length=20,initial="R1")
    category=forms.CharField(label="Kategori",max_length=100)
    classification=forms.ChoiceField(label="Jenis indikator",choices=[("","Pilih jenis"),("Leading","Leading (peringatan dini)"),("Lagging","Lagging (hasil/kejadian)")])
    indicator=text("Indikator KRI",3000)
    unit=forms.CharField(label="Satuan",max_length=100,help_text="Contoh: %, MW, hari, Rp, kali.")
    method=text("Definisi / metode pengukuran")
    green=text("Hijau — Aman",500,rows=2)
    yellow=text("Kuning — Hati-hati",500,rows=2)
    red=text("Merah — Bahaya",500,rows=2)
    frequency=forms.ChoiceField(label="Frekuensi")
    pic=text("PIC",500,rows=2)
    evidence=text("Sumber data / evidence",1500,rows=2)
    weight=forms.DecimalField(label="Bobot (%)",min_value=0,max_value=100,max_digits=7,decimal_places=4,help_text="Bobot usulan; tidak dinormalisasi atau diaktifkan otomatis.")
    target=forms.CharField(label="Target (opsional)",max_length=200,required=False)
    notes=text("Catatan BPO (opsional)",2000,False,rows=2)
    confirm=forms.BooleanField(label="Saya telah memeriksa indikator, metode, satuan, dan batas ambang agar tidak tumpang tindih. Data ini adalah usulan Draft.")

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["risk"].queryset=risks()
        self.fields["proposer"].choices=proposer_choices()
        freq={"Harian","Mingguan","Bulanan","Triwulanan","Semesteran","Tahunan","Real-time","Sesuai kejadian"}
        freq.update(v for v in Draft.objects.values_list("frequency",flat=True).distinct() if v and len(v)<=50)
        self.fields["frequency"].choices=[("","Pilih frekuensi")]+[(x,x) for x in sorted(freq)]

    def clean_code(self):
        return self.cleaned_data["code"].upper()

    def clean(self):
        d=super().clean()
        if d.get("risk") and d.get("code") and Draft.objects.filter(risk=d["risk"],code__iexact=d["code"]).exists():
            self.add_error("code","Kode sudah digunakan untuk risiko ini.")
        if all(d.get(k) for k in ("green","yellow","red")) and len({" ".join(d[k].casefold().split()) for k in ("green","yellow","red")})!=3:
            self.add_error("yellow","Ketiga ambang harus berbeda. Periksa kembali batasnya.")
        return d

    def build(self,user):
        d=self.cleaned_data
        stamp=timezone.now().isoformat()
        payload={k:d[k] for k in FIELDS}
        payload["risk_id"]=d["risk"].pk
        source=dict(source_kind="manual",source_document_status="Input manual — belum disepakati",
            entered_by=user.get_username(),entered_by_id=user.pk,entered_at=stamp,
            classification_note=d["classification"],target_unit=d["unit"],measurement_method=d["method"],
            target=d["target"],weight_pct=format(d["weight"],"f"),notes=d["notes"],proposed_takeout=False)
        sha=hashlib.sha256(json.dumps(dict(payload=payload,source_notes=source),ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        return Draft(**payload,source_file="Input manual PRISMA",source_page=1,source_sha256=sha,source_notes=source,
                     status="draft",review_notes="Usulan input manual; ambang dan bobot menunggu review MRK.")

def permitted(admin,request):
    return bool(request.user.is_active and request.user.is_superuser and admin.has_view_permission(request))

def create(admin,request):
    if not permitted(admin,request):
        raise PermissionDenied
    if request.method not in ("GET","POST"):
        return HttpResponseBadRequest("Metode tidak valid.")
    opts=admin.model._meta
    back=reverse(f"{admin.admin_site.name}:{opts.app_label}_{opts.model_name}_changelist")
    form=ManualKRIForm(request.POST if request.method=="POST" else None)
    quality=None
    if request.method=="POST" and form.is_valid() and request.POST.get("action")=="review":
        from .kri_kqr_views import examine
        quality=examine(form.build(request.user))
    elif request.method=="POST" and form.is_valid():
        try:
            with transaction.atomic():
                r=form.build(request.user)
                from . import kri_takeout_state as take
                peers=list(Draft.objects.select_for_update().filter(risk_id=r.risk_id,proposer=r.proposer,domain=r.domain).order_by("pk"))
                if peers and any(x.agreement_items.exists() for x in peers) and (any(take.proposed(x) for x in peers) or take.approval(peers[0])[0]):
                    raise ValidationError("Kelompok pembobotan sudah terikat BA; perubahan cakupan memerlukan prosedur formal.")
                r.full_clean()
                r.save(force_insert=True)
        except (IntegrityError,ValidationError) as exc:
            if isinstance(exc,ValidationError):
                form.add_error(None,"Data belum valid: "+"; ".join(exc.messages))
            else:
                form.add_error("code","Kode sudah digunakan atau penyimpanan ditolak. Periksa data.")
        else:
            messages.success(request,f"KRI {r.code} tersimpan sebagai Draft; belum aktif untuk monitoring/EWS.")
            # Return to the matrix filtered to the new code.
            from urllib.parse import urlencode
            return redirect(back+"?"+urlencode({"q":r.code}))
    return render(request,"admin/corporate_risk/corporatekridraft/manual.html",
                  dict(admin.admin_site.each_context(request),opts=opts,title="Tambah KRI Manual 2027",form=form,back=back,quality=quality))
