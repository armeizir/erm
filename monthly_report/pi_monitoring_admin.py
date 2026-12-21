"""Scoped Annex 3 / 5 working papers; no changes to report data or approval."""
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from .pi_monitoring_core import tables, FROZEN

class PiMonitoringMixin:
    def get_urls(self):
        return [
            path("<int:object_id>/pi-monitoring/", self.admin_site.admin_view(self.pi_monitoring_view), name="monthly_report_monthlyriskreport_pi_monitoring"),
            path("<int:object_id>/pi-monitoring/xlsx/", self.admin_site.admin_view(self.pi_monitoring_xlsx), name="monthly_report_monthlyriskreport_pi_monitoring_xlsx"),
        ] + super().get_urls()

    def pi_monitoring_link(self, obj):
        if not obj or not obj.pk:
            return "-"
        url = reverse(f"{self.admin_site.name}:monthly_report_monthlyriskreport_pi_monitoring", args=[obj.pk])
        return format_html('<a class="button" href="{}">Kertas Kerja PI</a>', url)
    pi_monitoring_link.short_description = "PI MRK-02"

    def _pi_report(self, request, pk):
        if request.method != "GET":
            raise PermissionDenied
        if not self.has_view_permission(request):
            raise PermissionDenied
        report = self.get_object(request, pk)
        if report is None:
            raise Http404
        if not self.has_view_permission(request, report):
            raise PermissionDenied
        return report

    def _pi_data(self, report):
        items = list(report.items.select_related("risk_event", "report").order_by("pk"))
        return tables(items), sum(not i.profile_snapshot for i in items) if report.status in FROZEN else 0

    def pi_monitoring_view(self, request, object_id):
        report = self._pi_report(request, object_id)
        content, missing = self._pi_data(report)
        prefix = f"{self.admin_site.name}:monthly_report_monthlyriskreport"
        context = {**self.admin_site.each_context(request), "title":"Kertas Kerja Pemantauan PI MRK-02 — Draft Rev.06",
            "report":report,"tables":content,"missing_snapshot":missing,
            "web_url":reverse(prefix+"_web",args=[report.pk]),
            "heatmap_url":reverse(prefix+"_peta_risiko_iiic",args=[report.pk]),
            "excel_url":reverse(prefix+"_pi_monitoring_xlsx",args=[report.pk]) if report.status=="approved" else None}
        res = TemplateResponse(request,"admin/monthly_report/pi_monitoring.html",context)
        res["Cache-Control"]="private, no-store"
        return res

    def pi_monitoring_xlsx(self, request, object_id):
        report = self._pi_report(request, object_id)
        if report.status != "approved":
            raise PermissionDenied("Ekspor hanya untuk MRR Approved.")
        content, missing = self._pi_data(report)
        from .pi_monitoring_excel import build
        output = build(content, str(report.periode.nama_periode), report.pk, missing)
        response = HttpResponse(output, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"] = f'attachment; filename="PI_MRK02_MRR_{report.pk}_WORKING.xlsx"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response
