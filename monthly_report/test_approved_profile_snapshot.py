from datetime import date
from io import BytesIO

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from masterdata.models import PeriodeLaporan, TahunBuku
from monthly_report.admin import MonthlyRiskReportAdmin
from monthly_report.excel_reports import build_monthly_risk_report_excel
from monthly_report.models import MonthlyRiskReport, MonthlyRiskReportItem
from riskproject.admin_site import risk_admin_site

ALTERED = "ALTERED AFTER APPROVAL"


class ApprovedReportProfileSnapshotTests(TestCase):
    def setUp(self):
        from monthly_report.tests import MonthlyRiskReportAdminTests as fixtures

        users = get_user_model().objects
        self.prepared_by = users.create_user("prep_snapshot", is_staff=True)
        self.approver = users.create_user("approver_snapshot", is_staff=True)
        self.admin_user = users.create_superuser("root_snapshot", password="x")
        self.tahun_buku = TahunBuku.objects.create(tahun=2026)
        self.periode = PeriodeLaporan.objects.create(
            tahun_buku=self.tahun_buku, kode_periode="2026-09", nama_periode="9/2026",
            jenis_periode="bulanan", tanggal_mulai=date(2026, 9, 1), tanggal_selesai=date(2026, 9, 30),
        )
        self.report = fixtures._report(self, "BID SNAPSHOT")
        self.risk = fixtures._risk_item(self, self.report)
        MonthlyRiskReportItem.objects.create(report=self.report, risk_event=self.risk)
        MonthlyRiskReport.objects.filter(pk=self.report.pk).update(
            status="under_review", approved_by=self.approver)
        self.report.refresh_from_db()

    def approve(self):
        MonthlyRiskReportAdmin(MonthlyRiskReport, risk_admin_site)._apply_flow_action(
            self.report, "approve", self.approver)

    def alter_live_profile(self):
        self.risk.rencana_perlakuan_risiko = ALTERED
        self.risk.save()

    def excel_plan(self):
        self.report.refresh_from_db()
        output, _ = build_monthly_risk_report_excel(self.report)
        return load_workbook(BytesIO(output.getvalue()))["III.B"].cell(11, 8).value

    def web_html(self):
        self.client.force_login(self.admin_user)
        url = reverse("risk_admin:monthly_report_monthlyriskreport_web", args=[self.report.pk])
        return self.client.get(url).content.decode()

    def test_approved_report_renders_snapshot(self):
        self.approve()
        self.alter_live_profile()
        self.assertEqual(self.excel_plan(), "Mitigasi")
        html = self.web_html()
        self.assertIn("Mitigasi", html)
        self.assertNotIn(ALTERED, html)

    def test_draft_report_shows_live_values(self):
        self.report.status = "draft"
        self.report.save(update_fields=["status"])
        self.alter_live_profile()
        self.assertIn(ALTERED, self.web_html())

    def test_return_to_revision_releases_snapshot(self):
        self.approve()
        self.report.status = "revision"
        self.report.save(update_fields=["status", "updated_at"])
        self.alter_live_profile()
        self.assertIn(ALTERED, self.web_html())
        self.assertIsNone(self.report.items.get().profile_snapshot)

    def test_history_rows_are_read_only_in_item_admin(self):
        from django.test import RequestFactory
        from risk.admin import ReAssessmentItemAdmin
        from risk.models import ReAssessmentItem

        ReAssessmentItem.objects.filter(pk=self.risk.pk).update(is_active=False)
        self.risk.refresh_from_db()
        request = RequestFactory().get("/")
        request.user = self.admin_user
        item_admin = ReAssessmentItemAdmin(ReAssessmentItem, risk_admin_site)
        self.assertFalse(item_admin.has_change_permission(request, self.risk))
        self.assertFalse(item_admin.has_delete_permission(request, self.risk))
