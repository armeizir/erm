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


class AddFormStatusTests(ReportFixtureMixin, TestCase):
    def test_add_form_cannot_set_status(self):
        from risk.models import PenugasanUnitBisnis
        report = self.make_report("BID ADD")
        unit = report.reassessment.unit_bisnis
        PenugasanUnitBisnis.objects.create(
            unit_bisnis=unit, user=self.reviewer, peran=PenugasanUnitBisnis.ROLE_RISK_CHAMPION)
        PenugasanUnitBisnis.objects.create(
            unit_bisnis=unit, user=self.prepared_by, peran=PenugasanUnitBisnis.ROLE_RISK_OFFICER)
        ra = ReAssessmentSummary.objects.create(
            judul="Profil Baru", tahun=2026, unit_bisnis=unit,
            kontrak_manajemen=report.reassessment.kontrak_manajemen)
        self.client.force_login(self.admin_user)
        add_url = reverse("risk_admin:monthly_report_monthlyriskreport_add")
        mgmt = {}
        for fs in self.client.get(add_url).context["inline_admin_formsets"]:
            pre = fs.formset.prefix
            mgmt.update({f"{pre}-TOTAL_FORMS": "0", f"{pre}-INITIAL_FORMS": "0",
                         f"{pre}-MIN_NUM_FORMS": "0", f"{pre}-MAX_NUM_FORMS": "1000"})
        r = self.client.post(
            add_url,
            {"reassessment": ra.pk, "bulan_laporan": "3", "status": "approved",
             "approved_by": self.approver.pk, "versi": "1",
             **mgmt},
        )
        new = MonthlyRiskReport.objects.filter(reassessment=ra).first()
        self.assertIsNotNone(new, (r.status_code, r.context_data["adminform"].form.errors,
                                   [f.errors for f in r.context_data["inline_admin_formsets"] and [i.formset for i in r.context_data["inline_admin_formsets"]]]) if r.status_code == 200 else r.status_code)
        self.assertEqual(new.status, "draft")
        new.approved_by = self.approver
        new.save()
        self.client.post(self.flow_url(new, "approve"))
        new.refresh_from_db()
        self.assertEqual(new.status, "draft")


class EditorFixtureMixin(ReportFixtureMixin):
    """A unit editor (non-superuser) holding all monthly_report permissions."""

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Permission
        from risk.models import PenugasanUnitBisnis
        self.editor = self.prepared_by
        self.editor.is_staff = True
        self.editor.save()
        self.editor.user_permissions.set(
            Permission.objects.filter(content_type__app_label="monthly_report"))
        self.PUB = PenugasanUnitBisnis

    def make_unit_report(self, name, **kw):
        report = self.make_report(name, **kw)
        unit = report.reassessment.unit_bisnis
        self.PUB.objects.create(unit_bisnis=unit, user=self.reviewer, peran=self.PUB.ROLE_RISK_CHAMPION)
        self.PUB.objects.create(unit_bisnis=unit, user=self.editor, peran=self.PUB.ROLE_RISK_OFFICER)
        return report

    def change_post(self, client, report, **overrides):
        url = reverse("risk_admin:monthly_report_monthlyriskreport_change", args=[report.pk])
        ctx = client.get(url).context
        data = {}
        for name, bf in ctx["adminform"].form.fields.items():
            val = ctx["adminform"].form[name].value()
            if val is not None:
                data[name] = val
        for fs in ctx["inline_admin_formsets"]:
            f = fs.formset
            if f.prefix == "items" or not f.forms or True:
                pre = f.prefix
                data.update({f"{pre}-TOTAL_FORMS": str(len(f.forms)), f"{pre}-INITIAL_FORMS": str(len(f.initial_forms)),
                             f"{pre}-MIN_NUM_FORMS": "0", f"{pre}-MAX_NUM_FORMS": "1000"})
        data.update(overrides)
        return client.post(url, data)


class ApproverFrozenTests(EditorFixtureMixin, TestCase):
    def test_approver_frozen_after_submit(self):
        for status, frozen in (("submitted", True), ("under_review", True),
                               ("draft", False), ("revision", False)):
            report = self.make_unit_report(f"BID {status}", status=status,
                                           reviewed_by=self.reviewer, approved_by=self.approver, versi=1)
            client = Client()
            client.force_login(self.editor)
            r = self.change_post(client, report, approved_by=self.editor.pk, versi="7", bulan_laporan="5")
            report.refresh_from_db()
            if frozen:
                self.assertEqual((report.approved_by_id, report.versi), (self.approver.pk, 1), status)
                self.assertEqual(report.periode.tanggal_mulai.month, 2, status)
            else:
                self.assertEqual((report.approved_by_id, report.versi), (self.editor.pk, 7),
                                 (status, r.status_code))
                self.assertEqual(report.periode.tanggal_mulai.month, 5, status)

    def test_content_inlines_frozen_after_submit(self):
        from django.contrib.admin.sites import AdminSite
        from monthly_report.admin import (
            MonthlyRiskReportChangeInline, MonthlyRiskReportItemInline, MonthlyRiskReportLossEventInline)
        from types import SimpleNamespace
        req = SimpleNamespace(user=self.admin_user)
        for cls in (MonthlyRiskReportItemInline, MonthlyRiskReportChangeInline, MonthlyRiskReportLossEventInline):
            inl = cls(MonthlyRiskReport, AdminSite())
            for st, ok in (("submitted", False), ("draft", True)):
                obj = SimpleNamespace(status=st, is_locked=False)
                self.assertEqual(inl.has_add_permission(req, obj), ok, (cls, st))
                if not ok:
                    self.assertEqual(inl.get_extra(req, obj), 0, (cls, st))
