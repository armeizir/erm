"""Resolve BA signers from existing PRISMA users and position history."""
import re
from django import forms
from django.contrib.auth.models import Group
from django.db.models import Q
from django.utils import timezone
from risk.models import RiwayatJabatanUser
from masterdata.models import OrganizationUnit, OrganizationUnitAccessGroup

KEYS=("bpo","mrk","dir_bpo","dir_mrk")
LABELS=dict(bpo="BPO",mrk="MRK",dir_bpo="Direktur Pembina BPO",dir_mrk="Direktur Pembina MRK")

def unit_key(value):
    v=re.sub(r"[^A-Z0-9]+"," ",str(value or "").upper()).strip()
    v=re.sub(r"^(UB|BID|BIDANG|UNIT BISNIS) ","",v)
    if v=="KITRANS":v="KITRAN"
    return v

def unit_groups(unit):
    """Use exact normalized code/name only; do not infer from substrings."""
    key=unit_key(unit)
    if not key:return []
    orgs=[o for o in OrganizationUnit.objects.all() if key in (unit_key(o.code),unit_key(o.name))]
    direct=[g.pk for g in Group.objects.all() if unit_key(g.name)==key]
    if len(orgs)>1:return []
    if orgs:
        ids=list(OrganizationUnitAccessGroup.objects.filter(organization_unit=orgs[0],aktif=True).values_list("group_id",flat=True).distinct())
        return ids
    return direct if len(direct)==1 else []

def director(role):
    return bool(re.match(r"^(?:PLT\.?\s+|PLH\.?\s+)?(?:DIREKTUR\b|DIR(?:[A-Z]+)?\b)",role.strip().upper()))

def available_positions(groups=None, directors=False):
    rows=RiwayatJabatanUser.objects.filter(user__is_active=True).select_related("user")
    if groups is not None:
        rows=rows.filter(user__groups__pk__in=groups).distinct()
    rows=rows.order_by("user__first_name","user__last_name","user__username","-tanggal_mulai","pk")
    ids=[p.pk for p in rows if p.user.get_full_name().strip() and p.jabatan.strip() and (director(p.jabatan) if directors else True)]
    return RiwayatJabatanUser.objects.filter(pk__in=ids).select_related("user").order_by("user__first_name","user__last_name","user__username","-tanggal_mulai","pk")

def valid_on(position, day):
    return position.tanggal_mulai<=day and (position.tanggal_selesai is None or position.tanggal_selesai>=day)

class PositionSelect(forms.Select):
    def create_option(self,name,value,label,selected,index,subindex=None,attrs=None):
        option=super().create_option(name,value,label,selected,index,subindex=subindex,attrs=attrs)
        p=getattr(value,"instance",None)
        if p:
            option["attrs"].update({"data-role":p.jabatan,"data-start":p.tanggal_mulai.isoformat(),
                                    "data-end":p.tanggal_selesai.isoformat() if p.tanggal_selesai else ""})
        return option

class PositionField(forms.ModelChoiceField):
    def label_from_instance(self,p):
        return f"{p.user.get_full_name()} — {p.jabatan} ({p.user.get_username()})"

def configure_signers(form,proposers):
    groups={g for unit in proposers for g in unit_groups(unit)}
    mrk=unit_groups("BID MRK")
    directors=available_positions(directors=True)
    qs={"bpo":available_positions(groups),"mrk":available_positions(mrk),"dir_bpo":directors,"dir_mrk":directors}
    for key in KEYS:
        form.fields[key+"_position"].queryset=qs[key]
    form.fields["meeting_date"].initial=timezone.localdate
    form.signer_warnings=[]
    if len(proposers)>1:
        form.signer_warnings.append("Filter matriks ke satu BPO agar daftar nama lebih spesifik.")
    for u in sorted(proposers):
        if not unit_groups(u):form.signer_warnings.append("Pemetaan grup/unit belum ditemukan atau ambigu: "+u)
    if not mrk:form.signer_warnings.append("Pemetaan grup BID MRK belum ditemukan atau ambigu.")
    for k in KEYS:
        if not qs[k].exists():form.signer_warnings.append("Belum ada user aktif dengan riwayat jabatan untuk "+LABELS[k]+". Lengkapi master User/Riwayat Jabatan.")

def signer_field(label):
    return PositionField(label="Nama "+label,queryset=RiwayatJabatanUser.objects.none(),widget=PositionSelect(),
        empty_label="Pilih user dan jabatan")

def resolve_signers(cleaned,proposer):
    """Never trust a posted name, role, or inferred director authority."""
    groups={"bpo":unit_groups(proposer),"mrk":unit_groups("BID MRK")}
    day=cleaned["meeting_date"]
    result={}
    for key in KEYS:
        p=RiwayatJabatanUser.objects.select_related("user").filter(pk=cleaned[key+"_position"].pk).first()
        if not p or not p.user.is_active or not valid_on(p,day) or not p.user.get_full_name().strip() or not p.jabatan.strip():
            raise forms.ValidationError("Riwayat jabatan "+LABELS[key]+" tidak berlaku pada tanggal BA atau user tidak aktif.")
        if key in groups and not p.user.groups.filter(pk__in=groups[key]).exists():
            raise forms.ValidationError("User "+LABELS[key]+" tidak sesuai unit yang dipilih atau pemetaan unit belum tersedia.")
        if key.startswith("dir_") and not director(p.jabatan):
            raise forms.ValidationError("Jabatan "+LABELS[key]+" bukan direktur pada master riwayat jabatan.")
        result[key]={"user_id":p.user_id,"position_id":p.pk,"role":p.jabatan,"name":p.user.get_full_name().strip()}
    if result["bpo"]["user_id"]==result["mrk"]["user_id"]:
        raise forms.ValidationError("BPO dan MRK harus merupakan user berbeda.")
    if {result[k]["user_id"] for k in ("bpo","mrk")} & {result[k]["user_id"] for k in ("dir_bpo","dir_mrk")}:
        raise forms.ValidationError("User BPO/MRK tidak boleh merangkap sebagai direktur pada BA yang sama.")
    return result
