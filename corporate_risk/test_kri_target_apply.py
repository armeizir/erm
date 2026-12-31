import re

from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, RequestFactory, TestCase

from riskproject.admin_site import risk_admin_site

from . import kri_target_apply as service
from . import kri_kqr_views as kqr


class TargetApplyIntegrationTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        Profile = apps.get_model(
            "risk", "ProfilRisikoKorporatSummary"
        )

        Risk = apps.get_model(
            "risk", "ProfilRisikoKorporatItem"
        )

        Bumn = apps.get_model(
            "masterdata", "MasterBUMN"
        )

        cls.KRI = apps.get_model(
            "corporate_risk", "CorporateKRIDraft"
        )

        bumn = Bumn.objects.create(
            nama="PT UAT Target",
            kode="UATTARGET",
        )

        cls.profile = Profile.objects.create(
            judul="Profil UAT Target 2027",
            tahun=2027,
            kode_perusahaan="PLNBATAM",
            nama_perusahaan="PT PLN Batam",
            status="draft",
        )

        risk = Risk.objects.create(
            summary=cls.profile,
            no_item=1,
            no_risiko=1,
            bumn=bumn,
            sasaran_korporat="UAT target",
            peristiwa_risiko="Risiko UAT Target",
        )

        User = get_user_model()

        cls.mrk = User.objects.create_superuser(
            username="target_apply_mrk",
            password=None,
        )

        cls.other = User.objects.create_superuser(
            username="target_apply_other",
            password=None,
        )

        cls.outsider = User.objects.create_superuser(
            username="target_apply_outsider",
            password=None,
        )

        group, _ = Group.objects.get_or_create(
            name="BID MRK"
        )

        group.permissions.add(
            Permission.objects.get(
                content_type__app_label="corporate_risk",
                codename="verify_kri_review",
            )
        )

        cls.mrk.groups.add(group)
        cls.other.groups.add(group)

        for i, weight in enumerate(("60", "40"), 1):

            cls.KRI.objects.create(
                risk=risk,
                code=f"UAT-TARGET-{i}",
                proposer="BID KEU",
                domain="BU",
                category="UAT",
                indicator=f"Indikator target UAT {i}",
                green=">=90%",
                yellow="80-<90%",
                red="<80%",
                frequency="Bulanan",
                pic="UAT",
                evidence="Data UAT",
                source_file="Input UAT",
                source_page=1,
                source_sha256=f"{i:064x}",
                source_notes={
                    "weight_pct": weight,
                    "target_unit": "%",
                    "target": "",
                    "classification_note": "Leading",
                    "measurement_method": "Metode UAT",
                },
                revision="R1",
                status="draft",
            )

    def admin(self):
        return risk_admin_site._registry[self.KRI]

    def request(self, user=None):

        request = RequestFactory().post("/")

        request.user = user or self.mrk

        return request

    def rows(self):

        return self.KRI.objects.filter(
            risk__summary=self.profile
        ).order_by("pk")

    def items(self):

        return [
            {
                "pk": row.pk,
                "target": "95%",
                "reference": "RKAP UAT 2027",
            }
            for row in self.rows()
        ]

    def snapshot(self):
        return list(self.rows().values())

    def token(self):

        return service.issue_token(
            self.admin(),
            self.request(),
            self.profile,
            self.items(),
        )

    def commit(self, token, user=None, confirmed=True):

        return service.commit(
            self.admin(),
            self.request(user),
            self.profile,
            token,
            "Persetujuan target UAT",
            confirmed,
        )

    def test_actual_target_save_and_audit(self):

        before = self.snapshot()

        token = self.token()

        self.assertEqual(
            self.snapshot(), before
        )

        result = self.commit(token)

        self.assertEqual(result["count"], 2)

        after = self.snapshot()

        for old, new in zip(before, after):

            for field in old:

                if field != "source_notes":

                    self.assertEqual(
                        old[field], new[field]
                    )

            notes = new["source_notes"]

            self.assertEqual(notes["target"], "95%")

            self.assertEqual(
                notes["target_reference"],
                "RKAP UAT 2027",
            )

            self.assertEqual(
                notes["weight_pct"],
                old["source_notes"]["weight_pct"],
            )

            history = notes["draft_history"][-1]

            self.assertEqual(
                history["source"],
                "batch_target_apply",
            )

            self.assertEqual(
                history["actor_id"], self.mrk.pk
            )

            self.assertEqual(
                history["batch_id"],
                result["batch_id"],
            )

            self.assertEqual(
                notes["draft_revision"], 1
            )

            self.assertEqual(
                {x["field"] for x in history["changes"]},
                {"target", "target_reference"},
            )

        with self.assertRaises(ValidationError):
            self.commit(token)

        self.assertEqual(self.snapshot(), after)

    def test_invalid_target_and_reference(self):

        original = self.snapshot()

        for target, reference in (
            ("75%", "RKAP UAT"),
            ("95%", ""),
            ("", "RKAP UAT"),
        ):

            items = self.items()

            items[0]["target"] = target
            items[0]["reference"] = reference

            with self.assertRaises(ValidationError):

                service.issue_token(
                    self.admin(),
                    self.request(),
                    self.profile,
                    items,
                )

        self.assertEqual(self.snapshot(), original)

    def test_permission_and_actor_binding(self):

        original = self.snapshot()
        token = self.token()

        with self.assertRaises(PermissionDenied):

            service.issue_token(
                self.admin(),
                self.request(self.outsider),
                self.profile,
                self.items(),
            )

        for user in (self.outsider, self.other):

            with self.assertRaises(PermissionDenied):
                self.commit(token, user=user)

        self.assertEqual(self.snapshot(), original)

    def test_confirmation_expiry_and_tampering(self):

        original = self.snapshot()
        token = self.token()

        with self.assertRaises(ValidationError):
            self.commit(token, confirmed=False)

        with patch.object(service, "MAX_AGE", -1):

            with self.assertRaises(ValidationError):
                self.commit(token)

        with self.assertRaises(ValidationError):
            self.commit(token + "invalid")

        self.assertEqual(self.snapshot(), original)

    def test_stale_snapshot(self):

        token = self.token()

        row = self.rows().first()

        notes = dict(row.source_notes)
        notes["measurement_method"] = "Metode berubah"

        self.KRI.objects.filter(pk=row.pk).update(
            source_notes=notes
        )

        before = self.snapshot()

        with self.assertRaises(ValidationError):
            self.commit(token)

        self.assertEqual(self.snapshot(), before)

        with self.assertRaises(ValidationError):

            service.issue_token(
                self.admin(),
                self.request(),
                self.profile,
                self.items(),
                expected={
                    str(r.pk): "stale"
                    for r in self.rows()
                },
            )

    def test_pending_takeout_and_workflow_lock(self):

        row = self.rows().first()

        notes = dict(row.source_notes)

        notes["proposed_takeout"] = True

        self.KRI.objects.filter(pk=row.pk).update(
            source_notes=notes
        )

        with self.assertRaises(ValidationError):
            self.token()

        notes["proposed_takeout"] = False

        self.KRI.objects.filter(pk=row.pk).update(
            source_notes=notes
        )

        Workflow = apps.get_model(
            "corporate_risk", "KRIReviewWorkflow"
        )

        Workflow.objects.create(
            kri=row,
            state="submitted",
            submitter=self.outsider,
            subject_hash="a" * 64,
        )

        before = self.snapshot()

        with self.assertRaises(ValidationError):
            self.token()

        self.assertEqual(self.snapshot(), before)

    def test_actual_batch_rollback(self):

        original = self.snapshot()
        token = self.token()

        real_persist = service.persist
        calls = []

        def fail_second(plan, user, reason, batch_id):

            if calls:

                raise ValidationError(
                    "UAT kegagalan anggota kedua"
                )

            real_persist(
                plan, user, reason, batch_id
            )

            first = self.KRI.objects.get(
                pk=plan["row"].pk
            )

            self.assertEqual(
                first.source_notes["target"],
                "95%",
            )

            calls.append(first.pk)

        with patch.object(
            service,
            "persist",
            side_effect=fail_second,
        ):

            with self.assertRaises(ValidationError):
                self.commit(token)

        self.assertEqual(len(calls), 1)

        self.assertEqual(
            self.snapshot(), original
        )

    def test_http_preview_csrf_and_save(self):

        original = self.snapshot()

        client = Client(enforce_csrf_checks=True)

        client.force_login(self.mrk)

        url = (
            kqr.route(self.admin(), "kqr")
            + f"?profile={self.profile.pk}&target_batch=1"
        )

        response = client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response, "Preview Persetujuan MRK"
        )

        csrf = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"',
            response.content.decode(),
        )

        self.assertIsNotNone(csrf)

        items = self.items()

        payload = {
            "action": "prepare_target",
            "selected": [
                str(i["pk"]) for i in items
            ],
        }

        for i in items:

            payload["target_" + str(i["pk"])] = i["target"]

            payload[
                "reference_" + str(i["pk"])
            ] = i["reference"]

        self.assertEqual(
            client.post(url, payload).status_code,
            403,
        )

        payload["csrfmiddlewaretoken"] = csrf.group(1)

        response = client.post(url, payload)

        self.assertEqual(response.status_code, 200)

        token = response.context["approval_token"]

        self.assertTrue(token)

        self.assertContains(
            response, "Simpan Target Terpilih"
        )

        self.assertEqual(self.snapshot(), original)

        approval = {
            "action": "approve_target",
            "approval_token": token,
            "reason": "Persetujuan HTTP UAT",
            "confirm": "yes",
        }

        self.assertEqual(
            client.post(url, approval).status_code,
            403,
        )

        approval["csrfmiddlewaretoken"] = csrf.group(1)

        response = client.post(url, approval)

        self.assertEqual(response.status_code, 302)

        for row in self.rows():

            self.assertEqual(
                row.source_notes["target"], "95%"
            )

            self.assertEqual(
                row.source_notes["target_reference"],
                "RKAP UAT 2027",
            )
