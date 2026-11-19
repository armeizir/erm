import tempfile
from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.test import RequestFactory, TestCase, override_settings

from icofr.admin import (
    CSASampleAdmin,
    QuestionnaireSubmissionAdmin,
    RCMSetAdmin,
)
from icofr.models import (
    CSAAssessment,
    CSASample,
    ICoFRPeriod,
    ICoFRQuestion,
    ICoFRSchedule,
    ICoFRScheduleUnit,
    ICoFRStage,
    ICoFRWorkItem,
    QuestionnaireSubmission,
    RCMControl,
    RCMEntry,
    RCMMapping,
    RCMRisk,
    RCMSet,
)
from icofr.services.phase2 import distribute_schedule_stage
from masterdata.models import OrganizationUnit, OrganizationUnitUserAssignment
from riskproject.admin_site import risk_admin_site

User = get_user_model()


def _grant(user, *codenames):
    for code in codenames:
        user.user_permissions.add(Permission.objects.get(content_type__app_label="icofr", codename=code))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="icofr-sec-tests-"))
class SecurityBase(TestCase):
    def setUp(self):
        self.preparer = User.objects.create_user("prep", password="x", is_staff=True)
        self.other = User.objects.create_user("other", password="x", is_staff=True)
        self.reviewer = User.objects.create_user("review", password="x", is_staff=True)
        self.admin_user = User.objects.create_user("ico", password="x", is_staff=True)
        self.admin_user.groups.add(Group.objects.get_or_create(name="ROLE - ICOFR ADMIN")[0])
        self.superuser = User.objects.create_superuser("root", password="x")
        self.org = OrganizationUnit.objects.create(code="KP-MRK", name="Kantor Pusat - MRK")
        for user, primary in ((self.preparer, True), (self.reviewer, False)):
            OrganizationUnitUserAssignment.objects.create(
                user=user, organization_unit=self.org, utama=primary, aktif=True,
                tanggal_mulai=date(2026, 1, 1),
            )
        self.rcm = RCMSet.objects.create(rcm_type="TLC", version="SEC-TEST")
        risk = RCMRisk.objects.create(rcm_set=self.rcm, reference="R.01", description="Risk")
        control = RCMControl.objects.create(rcm_set=self.rcm, reference="C.01", objective="o", description="d")
        entry = RCMEntry.objects.create(
            rcm_set=self.rcm, risk=risk, control=control, source_row_number=1,
            preparer_position="PREPARER", reviewer_position="REVIEWER", segment="Biaya Operasi",
        )
        self.rcm.finalize(self.admin_user)
        RCMMapping.objects.create(
            entry=entry, preparer_user=self.preparer, reviewer_user=self.reviewer,
            status=RCMMapping.Status.MAPPED, mapped_by=self.admin_user,
        )
        period = ICoFRPeriod.objects.create(
            year=2026, name="P", rcm_type="TLC", start_date=date(2026, 1, 1), end_date=date(2026, 6, 30)
        )
        self.schedule = ICoFRSchedule.objects.create(
            period=period, rcm_set=self.rcm, questionnaire_active=True,
            questionnaire_start=date(2026, 1, 5), questionnaire_end=date(2026, 1, 31),
            line1_active=True, line1_start=date(2026, 2, 1), line1_end=date(2026, 3, 31),
            created_by=self.admin_user,
        )
        ICoFRScheduleUnit.objects.create(
            schedule=self.schedule, organization_unit=self.org, questionnaire_active=True, line1_active=True
        )
        ICoFRQuestion.objects.create(rcm_type="TLC", sequence=1, question="Q1?")
        ICoFRQuestion.objects.create(rcm_type="TLC", sequence=2, question="Q2?")

    def req(self, user, method="get", path="/", data=None):
        request = getattr(RequestFactory(), method)(path, data or {})
        request.user = user
        return request


class CSASampleDeleteTests(SecurityBase):
    def test_csa_sample_delete_rules(self):
        distribute_schedule_stage(self.schedule, ICoFRStage.LINE1, user=self.admin_user)
        csa = CSAAssessment.objects.get()
        sample = CSASample.objects.create(assessment=csa, description="s")
        model_admin = CSASampleAdmin(CSASample, risk_admin_site)
        for user in (self.preparer, self.other, self.admin_user):
            _grant(user, "delete_csasample")
        can = lambda user: model_admin.has_delete_permission(self.req(user), sample)

        csa.status = CSAAssessment.Status.DRAFT
        csa.save()
        self.assertTrue(can(self.preparer))
        self.assertTrue(can(self.admin_user))
        self.assertTrue(can(self.superuser))
        self.assertFalse(can(self.other))

        for status in (CSAAssessment.Status.SUBMITTED, CSAAssessment.Status.APPROVED):
            csa.status = status
            csa.save()
            for user in (self.preparer, self.admin_user, self.superuser):
                self.assertFalse(can(user), (status, user))


class RCMActionTests(SecurityBase):
    def _set_draft(self):
        RCMSet.objects.filter(pk=self.rcm.pk).update(status=RCMSet.Status.DRAFT)

    def test_rcm_actions_require_change(self):
        model_admin = RCMSetAdmin(RCMSet, risk_admin_site)
        _grant(self.preparer, "view_rcmset")
        _grant(self.admin_user, "view_rcmset", "change_rcmset")
        request = self.req(self.preparer)
        self.assertNotIn("finalize_selected", model_admin.get_actions(request))
        self.assertNotIn("auto_map_selected", model_admin.get_actions(request))
        request = self.req(self.admin_user)
        self.assertIn("finalize_selected", model_admin.get_actions(request))
        self.assertIn("auto_map_selected", model_admin.get_actions(request))

    def test_rcm_action_post_by_view_only_user_changes_nothing(self):
        from django.urls import reverse
        self._set_draft()
        _grant(self.preparer, "view_rcmset")
        self.client.force_login(self.preparer)
        for action in ("finalize_selected", "auto_map_selected"):
            self.client.post(
                reverse("risk_admin:icofr_rcmset_changelist"),
                {"action": action, "_selected_action": [self.rcm.pk]},
            )
        self.rcm.refresh_from_db()
        self.assertEqual(self.rcm.status, RCMSet.Status.DRAFT)


class ImportConfirmTests(SecurityBase):
    def test_import_confirm_requires_add_permission(self):
        from unittest import mock

        from django.core.files.base import ContentFile
        from django.urls import reverse

        from icofr.models import RCMImportBatch

        batch = RCMImportBatch.objects.create(
            upload=ContentFile(b"x", name="x.xlsx"), original_filename="x.xlsx",
            status=RCMImportBatch.Status.VALIDATED, uploaded_by=self.admin_user,
        )
        url = reverse("risk_admin:icofr_rcm_import_confirm", args=[batch.pk])
        before = RCMSet.objects.count()
        self.client.force_login(self.preparer)
        with mock.patch("icofr.admin.import_batch") as imp:
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url).status_code, 403)
            imp.assert_not_called()
        self.assertEqual(RCMSet.objects.count(), before)

        _grant(self.admin_user, "add_rcmset", "view_rcmset")
        self.client.force_login(self.admin_user)
        self.assertEqual(self.client.get(url).status_code, 200)
        with mock.patch("icofr.admin.import_batch", return_value=self.rcm) as imp:
            self.assertEqual(self.client.post(url).status_code, 302)
            imp.assert_called_once()


class QuestionnaireTests(SecurityBase):
    def _submission(self):
        distribute_schedule_stage(self.schedule, ICoFRStage.QUESTIONNAIRE, user=self.admin_user)
        submission = QuestionnaireSubmission.objects.get()
        submission.answers.update(answer=False)
        return submission

    def test_admin_note_readonly_for_preparer(self):
        submission = self._submission()
        model_admin = QuestionnaireSubmissionAdmin(QuestionnaireSubmission, risk_admin_site)
        self.assertIn("admin_note", model_admin.get_readonly_fields(self.req(self.preparer), submission))
        self.assertNotIn("admin_note", model_admin.get_readonly_fields(self.req(self.admin_user), submission))
        self.assertNotIn("admin_note", model_admin.get_readonly_fields(self.req(self.superuser), submission))

    def test_submit_only_from_ready_draft_rejected(self):
        S = QuestionnaireSubmission.Status
        submission = self._submission()
        for status in (S.REQUESTED, S.FINISH, S.APPROVED):
            QuestionnaireSubmission.objects.filter(pk=submission.pk).update(status=status)
            ICoFRWorkItem.objects.filter(pk=submission.work_item_id).update(status=ICoFRWorkItem.Status.APPROVED)
            submission.refresh_from_db()
            with self.assertRaises(ValidationError):
                submission.submit()
            submission.refresh_from_db()
            submission.work_item.refresh_from_db()
            self.assertEqual(submission.status, status)
            self.assertEqual(submission.work_item.status, ICoFRWorkItem.Status.APPROVED)
        for status in (S.READY, S.DRAFT, S.REJECTED):
            QuestionnaireSubmission.objects.filter(pk=submission.pk).update(status=status)
            submission.refresh_from_db()
            submission.submit()
            self.assertEqual(submission.status, S.FINISH)


class PrivateFilesTests(SecurityBase):
    def setUp(self):
        from pathlib import Path
        from unittest import mock

        from monthly_report.evidence_storage import private_evidence_storage

        super().setUp()
        self.private_root = tempfile.mkdtemp(prefix="icofr-private-")
        for attr in ("base_location", "location"):
            patcher = mock.patch.object(private_evidence_storage, attr, self.private_root)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.Path = Path
        for user in (self.preparer, self.other):
            _grant(
                user, "view_csaassessment", "change_csaassessment", "view_csaevidence", "add_csaevidence",
                "change_csaevidence", "delete_csaevidence", "view_questionnairesubmission",
                "change_questionnairesubmission", "view_questionnaireevidence", "add_questionnaireevidence",
                "change_questionnaireevidence", "delete_questionnaireevidence",
            )

    def _csa(self):
        from icofr.models import CSAEvidence

        distribute_schedule_stage(self.schedule, ICoFRStage.LINE1, user=self.admin_user)
        csa = CSAAssessment.objects.get()
        from django.core.files.uploadedfile import SimpleUploadedFile

        ev = CSAEvidence.objects.create(assessment=csa, file=SimpleUploadedFile("a.txt", b"csa-secret"))
        return csa, ev

    def test_icofr_files_private_and_served_only_when_authorized(self):
        from django.conf import settings
        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.urls import reverse

        from icofr.models import CSAEvidence, QuestionnaireEvidence, RCMImportBatch

        csa, ev = self._csa()
        batch = RCMImportBatch.objects.create(upload=ContentFile(b"x", name="x.xlsx"), original_filename="x.xlsx")
        distribute_schedule_stage(self.schedule, ICoFRStage.QUESTIONNAIRE, user=self.admin_user)
        submission = QuestionnaireSubmission.objects.get()
        qev = QuestionnaireEvidence.objects.create(submission=submission, file=SimpleUploadedFile("q.txt", b"q-secret"))

        media = self.Path(settings.MEDIA_ROOT).resolve()
        for stored in (ev.file, qev.file, batch.upload):
            path = self.Path(stored.path).resolve()
            self.assertNotIn(media, (path, *path.parents))
            with self.assertRaises(ValueError):
                stored.url

        csa_url = reverse("risk_admin:icofr_csa_evidence_download", args=[csa.pk, ev.pk])
        q_url = reverse("risk_admin:icofr_questionnaire_evidence_download", args=[submission.pk, qev.pk])
        for user, ok in ((self.preparer, True), (self.admin_user, True), (self.superuser, True), (self.other, False)):
            self.client.force_login(user)
            r = self.client.get(csa_url)
            self.assertEqual(r.status_code, 200 if ok else 403, user)
            if ok:
                self.assertEqual(b"".join(r.streaming_content), b"csa-secret")
                self.assertEqual(r["X-Content-Type-Options"], "nosniff")
                self.assertIn("attachment", r["Content-Disposition"])
            self.assertEqual(self.client.get(q_url).status_code, 200 if ok else 403, user)
        self.client.logout()
        self.assertEqual(self.client.get(csa_url).status_code, 302)

        # File stored before the change (public MEDIA_ROOT, old relative name) is still served.
        default_storage.save("icofr/csa/2025/01/old.txt", ContentFile(b"legacy"))
        old = CSAEvidence.objects.create(assessment=csa, file="icofr/csa/2025/01/old.txt")
        self.client.force_login(self.preparer)
        r = self.client.get(reverse("risk_admin:icofr_csa_evidence_download", args=[csa.pk, old.pk]))
        self.assertEqual(b"".join(r.streaming_content), b"legacy")

    def test_html_upload_rejected(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from icofr.models import CSAEvidence

        csa, _ = self._csa()
        bad = CSAEvidence(assessment=csa, file=SimpleUploadedFile("x.html", b"<script>"))
        with self.assertRaises(ValidationError):
            bad.full_clean()

    def test_change_views_render_with_evidence(self):
        from django.urls import reverse

        from icofr.models import QuestionnaireEvidence
        from django.core.files.uploadedfile import SimpleUploadedFile

        csa, _ = self._csa()
        distribute_schedule_stage(self.schedule, ICoFRStage.QUESTIONNAIRE, user=self.admin_user)
        submission = QuestionnaireSubmission.objects.get()
        QuestionnaireEvidence.objects.create(submission=submission, file=SimpleUploadedFile("q.txt", b"q"))
        sample = CSASample.objects.create(assessment=csa, description="s")
        from icofr.models import CSAEvidence

        CSAEvidence.objects.create(assessment=csa, sample=sample, file=SimpleUploadedFile("s.txt", b"s"))
        views = lambda: [
            reverse("risk_admin:icofr_csaassessment_change", args=[csa.pk]),
            reverse("risk_admin:icofr_csa_review", args=[csa.pk]),
            reverse("risk_admin:icofr_questionnairesubmission_change", args=[submission.pk]),
            reverse("risk_admin:icofr_csasample_change", args=[sample.pk]),
        ]
        for status in (CSAAssessment.Status.DRAFT, CSAAssessment.Status.SUBMITTED):
            CSAAssessment.objects.filter(pk=csa.pk).update(status=status)
            QuestionnaireSubmission.objects.filter(pk=submission.pk).update(
                status=QuestionnaireSubmission.Status.DRAFT if status == "DRAFT" else QuestionnaireSubmission.Status.APPROVED
            )
            for user in (self.preparer, self.superuser):
                self.client.force_login(user)
                for url in views():
                    if user is self.preparer and "csasample" in url:
                        continue  # menu hidden for business users; covered for admins
                    self.assertEqual(self.client.get(url).status_code, 200, (status, user, url))

    def test_rcm_batch_change_view_and_download(self):
        from django.core.files.base import ContentFile
        from django.urls import reverse

        from icofr.models import RCMImportBatch

        batch = RCMImportBatch.objects.create(upload=ContentFile(b"wb", name="x.xlsx"), original_filename="x.xlsx")
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(reverse("risk_admin:icofr_rcmimportbatch_change", args=[batch.pk])).status_code, 200)
        r = self.client.get(reverse("risk_admin:icofr_rcm_batch_download", args=[batch.pk]))
        self.assertEqual(b"".join(r.streaming_content), b"wb")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("risk_admin:icofr_rcm_batch_download", args=[batch.pk])).status_code, 403)


class CSAModelGuardTests(SecurityBase):
    def _submitted(self, result):
        distribute_schedule_stage(self.schedule, ICoFRStage.LINE1, user=self.admin_user)
        csa = CSAAssessment.objects.get()
        CSAAssessment.objects.filter(pk=csa.pk).update(status=CSAAssessment.Status.SUBMITTED, result=result)
        csa.refresh_from_db()
        return csa

    def test_approve_refuses_non_tat_without_samples(self):
        csa = self._submitted(CSAAssessment.Result.EFFECTIVE)
        with self.assertRaises(ValidationError):
            csa.approve(self.reviewer)
        csa.refresh_from_db()
        self.assertEqual(csa.status, CSAAssessment.Status.SUBMITTED)
        CSASample.objects.create(assessment=csa, description="s")
        csa.approve(self.reviewer)
        self.assertEqual(csa.status, CSAAssessment.Status.APPROVED)

    def test_approve_tat_without_samples_still_works(self):
        csa = self._submitted(CSAAssessment.Result.TAT)
        csa.approve(self.reviewer)
        self.assertEqual(csa.status, CSAAssessment.Status.APPROVED)

    def test_sample_delete_refused_for_submitted_and_approved(self):
        csa = self._submitted(CSAAssessment.Result.EFFECTIVE)
        sample = CSASample.objects.create(assessment=csa, description="s")
        for status in (CSAAssessment.Status.SUBMITTED, CSAAssessment.Status.APPROVED):
            CSAAssessment.objects.filter(pk=csa.pk).update(status=status)
            sample = CSASample.objects.get(pk=sample.pk)
            with self.assertRaises(ValidationError), transaction.atomic():
                sample.delete()
            self.assertTrue(CSASample.objects.filter(pk=sample.pk).exists())
        CSAAssessment.objects.filter(pk=csa.pk).update(status=CSAAssessment.Status.DRAFT)
        CSASample.objects.get(pk=sample.pk).delete()
        self.assertFalse(CSASample.objects.filter(pk=sample.pk).exists())


class LegacyEvidenceSaveTests(PrivateFilesTests):
    """C09: evidence stored before the deploy must not block saving the parent."""

    def _legacy(self, model, parent_field, parent, names):
        rows = []
        for name in names:
            row = model.objects.create(**{parent_field: parent, "file": "icofr/legacy/" + name})
            rows.append(row)
        # an .xls under the private root; the other file exists nowhere there
        legacy_dir = self.Path(self.private_root) / "icofr" / "legacy"
        legacy_dir.mkdir(parents=True)
        (legacy_dir / names[0]).write_bytes(b"old-xls")
        return rows

    def _post_untouched(self, admin_cls, model, obj, inline_prefix, rows, extra=None):
        from django.contrib.admin.sites import AdminSite  # noqa: F401

        self.client.force_login(self.superuser)
        from django.urls import reverse

        opts = model._meta
        url = reverse(f"risk_admin:{opts.app_label}_{opts.model_name}_change", args=[obj.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        form = response.context["adminform"].form
        data = {}
        for name in form.fields:
            value = form[name].value()
            if value not in (None, ""):
                data[name] = value.pk if hasattr(value, "pk") else value
        for ifs in response.context["inline_admin_formsets"]:
            fs = ifs.formset
            for f in fs.management_form:
                data[f"{fs.prefix}-{f.name}"] = f.value() if f.value() is not None else ""
            for f in fs.forms:
                for name in f.fields:
                    value = f[name].value()
                    if value in (None, "") or hasattr(value, "name"):
                        continue
                    data[f"{f.prefix}-{name}"] = value.pk if hasattr(value, "pk") else value
        return url, data

    def _check(self, model, parent_field, parent):
        from django.core.files.uploadedfile import SimpleUploadedFile

        rows = self._legacy(model, parent_field, parent, ["old.xls", "gone.pdf"])
        url, data = self._post_untouched(None, type(parent), parent, None, rows)
        response = self.client.post(url, data)
        errors = response.context["errors"] if response.status_code == 200 else None
        self.assertEqual(response.status_code, 302, errors)
        prefix = next(
            ifs.formset.prefix
            for ifs in self.client.get(url).context["inline_admin_formsets"]
            if ifs.formset.model is model
        )
        total = int(data[f"{prefix}-TOTAL_FORMS"])
        data[f"{prefix}-TOTAL_FORMS"] = total + 1
        data[f"{prefix}-{total}-file"] = SimpleUploadedFile("new.html", b"<html>")
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 200)

    def test_csa_with_legacy_evidence_saves(self):
        from icofr.models import CSAEvidence

        distribute_schedule_stage(self.schedule, ICoFRStage.LINE1, user=self.admin_user)
        self._check(CSAEvidence, "assessment", CSAAssessment.objects.get())

    def test_questionnaire_with_legacy_evidence_saves(self):
        from icofr.models import QuestionnaireEvidence

        distribute_schedule_stage(self.schedule, ICoFRStage.QUESTIONNAIRE, user=self.admin_user)
        self._check(QuestionnaireEvidence, "submission", QuestionnaireSubmission.objects.get())
