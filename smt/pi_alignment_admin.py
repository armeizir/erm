"""Read-only traceability for the existing Rev.06 document and dynamic annex."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.template.response import TemplateResponse
from django.urls import path, reverse, NoReverseMatch
from django.utils.html import format_html
from .pi_alignment_v2b import corporate_allowed, corporate_view, clean_view

# Stable keys of ordered_annex, not display positions.
MAPPING = {
    1: ("5.10.1","Pemantauan profil / MRR / pairing","Sebagian; audit konsultasi dan tindak lanjut lintas modul."),
    2: ("5.10.2","Penilaian Efektivitas Kontrol","Metode skor sesuai source V1; UAT dan pemberlakuan tetap diperlukan."),
    3: ("5.10.3","Kertas Kerja PI / MRR / KRI","3.A–B: kertas kerja MRR dan cakupan korporat live; level K/D/L sumber profil. Validasi format penuh dan peta III.C tetap diperlukan."),
    4: ("5.10.4","Laporan korporat / Quarterly LMR","Renderer existing; kesesuaian struktur A–F dan pengesahan belum diverifikasi."),
    5: ("5.10.5","MRR dan Kertas Kerja PI","MRR existing; prediksi, kompetensi dan dokumentasi belum dipetakan penuh."),
    6: ("5.10.6","Loss Event existing di MRR","Model sudah tersedia; waktu/lokasi, relasi dan status perlu audit lanjutan."),
    7: ("Lampiran 7","Process Designer / 4EP","Diagram ada di SMT; pemenuhan alur persetujuan lintas modul belum diverifikasi."),
}

class PiAlignmentMixin:
    def pi_corporate_view(self, request, object_id):
        return corporate_view(self, request, object_id)

    def pi_clean_view(self, request, object_id):
        return clean_view(self, request, object_id)

    def get_urls(self):
        return [path('<int:object_id>/pi-alignment/corporate/', self.admin_site.admin_view(self.pi_corporate_view), name=f'smt_{self.model._meta.model_name}_pi_corporate'),
                path('<int:object_id>/pi-alignment/clean-editorial/', self.admin_site.admin_view(self.pi_clean_view), name=f'smt_{self.model._meta.model_name}_pi_clean'), path("<int:object_id>/pi-alignment/", self.admin_site.admin_view(self.pi_alignment_view),
            name=f"smt_{self.model._meta.model_name}_pi_alignment")] + super().get_urls()

    def pi_alignment_link(self, obj):
        from .ordered_annex_v2 import is_target
        if not obj or not obj.pk or not is_target(obj):
            return "-"
        url=reverse(f"{self.admin_site.name}:smt_{self.model._meta.model_name}_pi_alignment",args=[obj.pk])
        return format_html('<a class="button" href="{}">Pemetaan PRISMA</a>',url)
    pi_alignment_link.short_description="Integrasi PI"

    def pi_alignment_view(self, request, object_id):
        from .ordered_annex import ANNEX_NAME,is_target,read_file,load_data,entries
        if request.method!="GET" or not self.has_view_permission(request):
            raise PermissionDenied
        obj=self.get_object(request,object_id)
        if obj is None or not is_target(obj):
            raise Http404
        if not self.has_view_permission(request,obj):
            raise PermissionDenied
        catalogue=[]; warning=""
        attachments=list(obj.lampiran.filter(nama=ANNEX_NAME,jenis="form")[:2])
        if len(attachments)==1:
            try:
                catalogue=entries(load_data(read_file(attachments[0].berkas)).data)
            except (ValidationError,OSError):
                warning="Katalog lampiran tidak dapat dibaca; periksa pengelolaan lampiran existing."
        else:
            warning="Katalog lampiran terintegrasi belum tersedia tepat satu berkas."
        rows=[]
        for entry in catalogue:
            clause,module,note=MAPPING.get(entry["key"],("Belum dipetakan","Belum dipetakan","Lampiran tambahan memerlukan review MRK."))
            rows.append({**entry,"clause":clause,"module":module,"note":note})
        removed=[n for n in MAPPING if n not in {entry["key"] for entry in catalogue}] if not warning else []
        links=[]
        for label,perm,name in [
            ("Penilaian Efektivitas Kontrol","risk.view_picontrolassessment","risk_picontrolassessment_changelist"),
            ("Laporan Risiko Bulanan","monthly_report.view_monthlyriskreport","monthly_report_monthlyriskreport_changelist"),
            ("Matriks KRI Korporat","corporate_risk.view_corporatekridraft","corporate_risk_corporatekridraft_changelist"),
            ("Loss Event MRR","monthly_report.view_monthlyriskreportlossevent","monthly_report_monthlyriskreportlossevent_changelist"),
        ]:
            if request.user.has_perm(perm):
                try: links.append((label,reverse(f"{self.admin_site.name}:{name}")))
                except NoReverseMatch: pass
        response=TemplateResponse(request,"admin/smt/pi_alignment.html",{
            **self.admin_site.each_context(request),"title":"Pemetaan PI MRK-02 dengan PRISMA","document":obj,
            "rows":rows,"warning":warning,"removed":removed,"links":links,
            "corporate_url":reverse(f"{self.admin_site.name}:smt_{self.model._meta.model_name}_pi_corporate",args=[obj.pk]) if corporate_allowed(request.user) else "",
            "clean_url":reverse(f"{self.admin_site.name}:smt_{self.model._meta.model_name}_pi_clean",args=[obj.pk]) if not warning and obj.status in {"draft","review"} and self.has_change_permission(request,obj) else ""})
        response["Cache-Control"]="private, no-store"
        return response
