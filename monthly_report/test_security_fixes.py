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


class ChildAdminLockTests(EditorFixtureMixin, TestCase):
    def test_child_admins_respect_approved_lock(self):
        from types import SimpleNamespace
        from django.contrib.admin.sites import AdminSite
        from monthly_report.admin import (
            MonthlyRiskReportChangeAdmin, MonthlyRiskReportItemAdmin,
            MonthlyRiskReportKMAlignmentAdmin, MonthlyRiskReportLossEventAdmin)
        from monthly_report.models import MonthlyRiskReportChange, MonthlyRiskReportItem
        from monthly_report.models import MonthlyRiskReportKMAlignment, MonthlyRiskReportLossEvent
        from django.test import RequestFactory

        open_rpt = self.make_unit_report("BID OPEN", status="draft")
        closed = self.make_unit_report("BID CLOSED", status="approved")
        locked = self.make_unit_report("BID LOCKED", status="draft", is_locked=True)
        submitted = self.make_unit_report("BID SUBMITTED", status="submitted")
        under_review = self.make_unit_report("BID UNDER REVIEW", status="under_review")
        revision = self.make_unit_report("BID REVISION", status="revision")
        req = RequestFactory().get("/")
        site = AdminSite()
        specs = [
            (MonthlyRiskReportItemAdmin, MonthlyRiskReportItem, lambda r: SimpleNamespace(report=r)),
            (MonthlyRiskReportChangeAdmin, MonthlyRiskReportChange, lambda r: SimpleNamespace(report=r)),
            (MonthlyRiskReportLossEventAdmin, MonthlyRiskReportLossEvent, lambda r: SimpleNamespace(report=r)),
            (MonthlyRiskReportKMAlignmentAdmin, MonthlyRiskReportKMAlignment,
             lambda r: SimpleNamespace(report_item=SimpleNamespace(report=r))),
        ]
        for user in (self.admin_user, self.editor):
            req.user = user
            for admin_cls, model, wrap in specs:
                ma = admin_cls(model, site)
                for rpt in (closed, locked, submitted, under_review):
                    self.assertFalse(ma.has_change_permission(req, wrap(rpt)), (admin_cls, rpt.status))
                    self.assertFalse(ma.has_delete_permission(req, wrap(rpt)), (admin_cls, rpt.status))
                self.assertTrue(ma.has_change_permission(req, wrap(open_rpt)), admin_cls)
                self.assertTrue(ma.has_delete_permission(req, wrap(open_rpt)), admin_cls)
                self.assertTrue(ma.has_change_permission(req, wrap(revision)), admin_cls)
        # FK choices exclude closed reports
        req.user = self.admin_user
        for admin_cls, model in ((MonthlyRiskReportChangeAdmin, MonthlyRiskReportChange),
                                 (MonthlyRiskReportLossEventAdmin, MonthlyRiskReportLossEvent)):
            field = admin_cls(model, site).formfield_for_foreignkey(model._meta.get_field("report"), req)
            self.assertEqual(set(field.queryset.values_list("pk", flat=True)), {open_rpt.pk, revision.pk})
        # end to end through URLs
        ch_closed = MonthlyRiskReportChange.objects.create(report=closed, jenis_perubahan=MonthlyRiskReportChange._meta.get_field("jenis_perubahan").choices[0][0])
        ch_open = MonthlyRiskReportChange.objects.create(report=open_rpt, jenis_perubahan=MonthlyRiskReportChange._meta.get_field("jenis_perubahan").choices[0][0])
        for user in (self.admin_user, self.editor):
            self.client.force_login(user)
            url = lambda o, v: reverse(f"risk_admin:monthly_report_monthlyriskreportchange_{v}", args=[o.pk])
            self.assertEqual(self.client.post(url(ch_closed, "change"), {"penjelasan": "x"}).status_code, 403)
            self.assertEqual(self.client.post(url(ch_closed, "delete"), {"post": "yes"}).status_code, 403)
            self.assertEqual(self.client.get(url(ch_open, "change")).status_code, 200)
        self.assertTrue(MonthlyRiskReportChange.objects.filter(pk=ch_closed.pk).exists())


class ImportWorkbookStorageTests(ReportFixtureMixin, TestCase):
    def test_import_workbook_not_under_media_root(self):
        from pathlib import Path
        from django.conf import settings
        from django.core.files.uploadedfile import SimpleUploadedFile
        from monthly_report.models import MonthlyRiskReportImportBatch

        report = self.make_report("BID IMPORT")
        batch = MonthlyRiskReportImportBatch.objects.create(
            report=report,
            source_file=SimpleUploadedFile("Rahasia Unit Mei 2026.xlsx", b"PK\x03\x04data"),
            original_filename="Rahasia Unit Mei 2026.xlsx",
            file_sha256="a" * 64,
            uploaded_by=self.admin_user,
        )
        path = Path(batch.source_file.path).resolve()
        media = Path(settings.MEDIA_ROOT).resolve()
        self.assertTrue(path.exists())
        self.assertNotIn(media, path.parents)
        self.assertNotIn("Rahasia", batch.source_file.name)
        self.assertNotIn("Mei", batch.source_file.name)
        with self.assertRaises(ValueError):
            batch.source_file.url
        with self.captureOnCommitCallbacks(execute=True):
            batch.discard_source_file()
        self.assertFalse(path.exists())
        batch.refresh_from_db()
        self.assertFalse(batch.source_file)

    def test_rolled_back_discard_keeps_file(self):
        from pathlib import Path
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.db import transaction
        from monthly_report.models import MonthlyRiskReportImportBatch

        report = self.make_report("BID ROLLBACK")
        batch = MonthlyRiskReportImportBatch.objects.create(
            report=report, source_file=SimpleUploadedFile("a.xlsx", b"PK\x03\x04data"),
            original_filename="a.xlsx", file_sha256="b" * 64, uploaded_by=self.admin_user)
        path = Path(batch.source_file.path)
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    batch.discard_source_file()
                    raise RuntimeError("apply failed")
            except RuntimeError:
                pass
        self.assertTrue(path.exists())
        batch.refresh_from_db()
        self.assertTrue(batch.source_file)

    def test_failed_upload_deletes_stored_file(self):
        from pathlib import Path
        from django.core.files.uploadedfile import SimpleUploadedFile
        from monthly_report.models import MonthlyRiskReportImportBatch

        report = self.make_report("BID IMPORT FAIL", status="draft")
        self.client.force_login(self.admin_user)
        url = reverse("risk_admin:monthly_report_monthlyriskreport_import_profile", args=[report.pk])
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"source_file": SimpleUploadedFile("x.xlsx", b"not a workbook")})
        batch = MonthlyRiskReportImportBatch.objects.get(report=report)
        self.assertEqual(batch.status, batch.STATUS_FAILED)
        self.assertFalse(batch.source_file)


class LiveReviewerTests(ReportFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        from risk.models import PenugasanUnitBisnis
        self.PUB = PenugasanUnitBisnis
        self.new_champion = get_user_model().objects.create_user(
            username="newchamp", email="newchamp@example.com", is_staff=True)

    def rotate_champion(self, report):
        unit = report.reassessment.unit_bisnis
        old = self.PUB.objects.get(unit_bisnis=unit, user=self.reviewer, peran=self.PUB.ROLE_RISK_CHAMPION)
        old.aktif = False
        old.save()
        self.PUB.objects.create(unit_bisnis=unit, user=self.new_champion, peran=self.PUB.ROLE_RISK_CHAMPION)

    def admin(self):
        from django.contrib.admin.sites import AdminSite
        from monthly_report.admin import MonthlyRiskReportAdmin
        return MonthlyRiskReportAdmin(MonthlyRiskReport, AdminSite())

    def submitted_report(self, name):
        report = self.make_report(name, status="submitted", reviewed_by=self.reviewer,
                                  approved_by=self.approver)
        self.PUB.objects.create(unit_bisnis=report.reassessment.unit_bisnis, user=self.reviewer,
                                peran=self.PUB.ROLE_RISK_CHAMPION)
        return report

    def test_review_uses_live_risk_champion(self):
        from django.core.exceptions import ValidationError
        report = self.submitted_report("BID LIVE")
        self.rotate_champion(report)
        adm = self.admin()
        with self.assertRaises(ValidationError):
            adm._apply_flow_action(report, "review", self.reviewer)
        with self.assertRaises(ValidationError):
            adm._apply_flow_action(report, "revise", self.reviewer, note="koreksi")
        report.refresh_from_db()
        self.assertEqual(report.status, "submitted")
        adm._apply_flow_action(report, "review", self.new_champion)
        report.refresh_from_db()
        self.assertEqual((report.status, report.reviewed_by_id), ("under_review", self.new_champion.pk))

    def test_new_champion_can_revise_and_superuser_keeps_access(self):
        report = self.submitted_report("BID LIVE2")
        self.rotate_champion(report)
        self.admin()._apply_flow_action(report, "revise", self.new_champion, note="koreksi")
        report.refresh_from_db()
        self.assertEqual((report.status, report.reviewed_by_id), ("revision", self.new_champion.pk))
        report2 = self.submitted_report("BID LIVE3")
        self.admin()._apply_flow_action(report2, "review", self.admin_user)
        report2.refresh_from_db()
        self.assertEqual(report2.status, "under_review")


class LiveRecipientsTests(ReportFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        from risk.models import PenugasanUnitBisnis
        User = get_user_model()
        self.PUB = PenugasanUnitBisnis

        def user(name):
            return User.objects.create_user(username=name, email=f"{name}@example.com", is_staff=True)

        self.old_champ, self.champ = user("oldchamp"), user("champ")
        self.old_officer, self.officer = user("oldofficer"), user("officer")
        self.approver_ok = user("approver_ok")
        self.moved = user("moved")

    def build(self, status, approver=None, tag="", **kw):
        report = self.make_report(f"BID MAIL {status}{tag}", status=status, reviewed_by=self.old_champ,
                                  approved_by=approver or self.moved, **kw)
        report.prepared_by = self.old_officer
        report.save()
        unit = report.reassessment.unit_bisnis
        group = unit
        group.user_set.add(self.approver_ok)
        mk = lambda u, role, aktif: self.PUB.objects.create(unit_bisnis=unit, user=u, peran=role, aktif=aktif)
        mk(self.old_champ, self.PUB.ROLE_RISK_CHAMPION, False)
        mk(self.champ, self.PUB.ROLE_RISK_CHAMPION, True)
        mk(self.old_officer, self.PUB.ROLE_RISK_OFFICER, False)
        mk(self.officer, self.PUB.ROLE_RISK_OFFICER, True)
        return report

    def all_addresses(self, delivery):
        return {a for key in ("recipients", "cc_recipients", "bcc_recipients") for a in delivery[key]}

    def test_pre_approval_mail_goes_to_live_designees(self):
        from django.core import mail
        from monthly_report.notifications import (
            resolve_monthly_report_notification_recipients, send_monthly_report_notification)
        stale = {"oldchamp@example.com", "oldofficer@example.com", "moved@example.com"}
        for status in ("draft", "revision", "submitted", "under_review"):
            report = self.build(status, approver=self.approver_ok if status == "under_review" else None)
            delivery = resolve_monthly_report_notification_recipients(report, delivery_mode="final")
            addresses = self.all_addresses(delivery)
            self.assertFalse(addresses & stale, (status, addresses))
            self.assertIn("officer@example.com", addresses, status)
            if status in ("draft", "revision", "submitted"):
                self.assertIn("champ@example.com", addresses, status)
            if status == "submitted":
                self.assertEqual(delivery["recipients"], ["champ@example.com"])
        # under_review with an approver who left the unit fails closed
        report = self.build("under_review", tag="-left")
        with self.assertRaises(Exception):
            resolve_monthly_report_notification_recipients(report, delivery_mode="final")
        # real send
        report = self.build("submitted", tag="-send")
        mail.outbox.clear()
        send_monthly_report_notification(report, delivery_mode="final")
        self.assertTrue(mail.outbox)
        sent = {a for m in mail.outbox for a in (*m.to, *m.cc, *m.bcc)}
        self.assertIn("champ@example.com", sent)
        self.assertFalse(sent & stale)

    def test_approved_recipients_unchanged(self):
        from monthly_report.notifications import monthly_report_notification_stage
        report = self.build("approved", approver=self.approver_ok)
        stage = monthly_report_notification_stage(report)
        self.assertEqual(stage["stage"], "completed")


class FreezeApprovedSnapshotsCommandTests(TestCase):
    """C15 backfill: reports approved before the deploy have no snapshot."""

    def setUp(self):
        from monthly_report.test_approved_profile_snapshot import ApprovedReportProfileSnapshotTests as Snap

        self.snap = Snap("test_approved_report_renders_snapshot")
        self.snap.setUp()
        self.snap.client = self.client
        # simulate a report approved before the deploy: approved, no snapshot
        MonthlyRiskReport.objects.filter(pk=self.snap.report.pk).update(status="approved")
        self.snap.report.refresh_from_db()
        self.assertIsNone(self.snap.report.items.get().profile_snapshot)

    def run_command(self, *args):
        from io import StringIO
        from django.core.management import call_command

        out = StringIO()
        call_command("freeze_approved_report_snapshots", *args, stdout=out)
        return out.getvalue()

    def test_dry_run_is_default_and_changes_nothing(self):
        self.run_command()
        self.run_command("--dry-run")
        self.assertIsNone(self.snap.report.items.get().profile_snapshot)

    def test_apply_freezes_values_against_later_live_edits(self):
        out = self.run_command("--apply")
        self.assertIn(str(self.snap.report.pk), out)
        self.snap.alter_live_profile()
        self.assertEqual(self.snap.excel_plan(), "Mitigasi")
        html = self.snap.web_html()
        self.assertNotIn("ALTERED AFTER APPROVAL", html)

    def test_apply_never_overwrites_existing_snapshots(self):
        from risk.models import ReAssessmentItem
        from monthly_report.models import MonthlyRiskReportItem

        first = self.snap.report.items.get()
        first.freeze_profile()
        first.save(update_fields=["profile_snapshot"])
        old = first.profile_snapshot["rencana_perlakuan_risiko"]
        extra = ReAssessmentItem.objects.get(pk=self.snap.risk.pk)
        extra.pk = None
        extra.is_active = False
        extra.save()
        second = MonthlyRiskReportItem.objects.create(report=self.snap.report, risk_event=extra)
        self.snap.alter_live_profile()
        ReAssessmentItem.objects.filter(pk=extra.pk).update(rencana_perlakuan_risiko="Y")
        self.run_command("--apply")
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.profile_snapshot["rencana_perlakuan_risiko"], old)
        self.assertEqual(second.profile_snapshot["rencana_perlakuan_risiko"], "Y")
