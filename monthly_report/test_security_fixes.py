from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse

from masterdata.models import PeriodeLaporan, TahunBuku
from monthly_report.models import MonthlyRiskReport
from risk.models import KontrakManajemen, ReAssessmentSummary


class ReportFixtureMixin:
    def setUp(self):
        User = get_user_model()
        self.admin_user = User.objects.create_superuser(username="admin", password="x")
        self.prepared_by = User.objects.create_user(username="prepared", password="x")
        self.reviewer = User.objects.create_user(username="reviewer", password="x", is_staff=True)
        self.approver = User.objects.create_user(username="approver", password="x", is_staff=True)
        self.tahun_buku = TahunBuku.objects.create(tahun=2026)
        self.periode = PeriodeLaporan.objects.create(
            tahun_buku=self.tahun_buku, kode_periode="2026-02", nama_periode="Februari 2026",
            jenis_periode="bulanan", tanggal_mulai=date(2026, 2, 1), tanggal_selesai=date(2026, 2, 28),
        )

    def make_report(self, name="BID X", **kw):
        group, _ = Group.objects.get_or_create(name=name)
        group.user_set.add(self.prepared_by, self.reviewer, self.approver)
        kontrak = KontrakManajemen.objects.create(judul=f"KM {name}", tahun=2026, unit_bisnis=group)
        ra = ReAssessmentSummary.objects.create(
            judul=f"Profil {name}", tahun=2026, unit_bisnis=group, kontrak_manajemen=kontrak)
        return MonthlyRiskReport.objects.create(
            tahun_buku=self.tahun_buku, periode=self.periode, reassessment=ra,
            prepared_by=self.prepared_by, **kw)

    def flow_url(self, report, action):
        return reverse("risk_admin:monthly_report_monthlyriskreport_flow_action", args=[report.pk, action])


class FlowActionCsrfTests(ReportFixtureMixin, TestCase):
    def test_flow_action_get_confirms_post_applies(self):
        cases = [("submit", "draft"), ("review", "submitted"), ("approve", "under_review")]
        for action, status in cases:
            report = self.make_report(f"BID {action}", status=status,
                                      reviewed_by=self.reviewer, approved_by=self.approver)
            client = Client(enforce_csrf_checks=True)
            client.force_login(self.admin_user)
            url = self.flow_url(report, action)
            r = client.get(url)
            self.assertEqual(r.status_code, 200, action)
            self.assertContains(r, "csrfmiddlewaretoken")
            report.refresh_from_db()
            self.assertEqual(report.status, status, action)
            self.assertEqual(client.post(url).status_code, 403, action)
            report.refresh_from_db()
            self.assertEqual(report.status, status, action)

    def test_flow_action_post_with_csrf_applies(self):
        report = self.make_report(status="under_review", reviewed_by=self.reviewer,
                                  approved_by=self.approver)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.approver)
        url = self.flow_url(report, "approve")
        client.get(url)
        token = client.cookies["csrftoken"].value
        r = client.post(url, {"csrfmiddlewaretoken": token})
        self.assertEqual(r.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.status, "approved")

    def test_revise_confirmation_still_works(self):
        report = self.make_report(status="submitted", reviewed_by=self.reviewer)
        client = Client()
        client.force_login(self.reviewer)
        r = client.get(self.flow_url(report, "revise"))
        self.assertContains(r, "correction_note")
