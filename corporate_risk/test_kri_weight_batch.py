from types import SimpleNamespace

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase

from unittest.mock import patch

from .kri_weight_batch import (
    choose_weights,
    issue_token,
    commit,
)


def row(pk, weight):
    return SimpleNamespace(
        pk=pk,
        source_notes={"weight_pct": weight}
    )


class BatchWeightTests(SimpleTestCase):

    def test_preserve_valid(self):
        mode, weights = choose_weights(
            [row(1, "60"), row(2, "40")],
            "preserve"
        )

        self.assertEqual(mode, "manual")
        self.assertEqual(
            weights,
            {"1": "60.00", "2": "40.00"}
        )

    def test_preserve_invalid_total(self):
        with self.assertRaises(ValidationError):
            choose_weights(
                [row(1, "60"), row(2, "35")],
                "preserve"
            )

    def test_equal_distribution(self):
        mode, weights = choose_weights(
            [row(1, "60"), row(2, "40")],
            "equal"
        )

        self.assertEqual(mode, "equal")
        self.assertEqual(
            weights,
            {"1": "50.00", "2": "50.00"}
        )

    def test_proportional(self):
        _, weights = choose_weights(
            [row(1, "30"), row(2, "60")],
            "proportional"
        )

        self.assertEqual(
            weights,
            {"1": "33.33", "2": "66.67"}
        )


class WeightBatchTransactionTests(TestCase):

    def test_rollback_entire_batch(self):

        user = SimpleNamespace(pk=1)
        profile = SimpleNamespace(pk=4)

        plans = [
            {
                "token_item": {
                    "anchor": pk,
                    "choice": "equal",
                    "expected": f"token-{pk}",
                    "preview": f"preview-{pk}",
                },
                "mode": "equal",
                "weights": {str(pk): "100.00"},
            }
            for pk in (1, 2)
        ]

        token = issue_token(user, profile, plans)

        def fail_second(*args):

            pk = args[1]

            if pk == 1:
                return Group.objects.create(
                    name="BATCH_ROLLBACK_UAT"
                )

            raise ValidationError(
                "Simulasi kegagalan kelompok kedua"
            )

        prefix = "corporate_risk.kri_weight_batch."

        with (
            patch(prefix + "require_permission"),
            patch(
                prefix + "load_groups",
                return_value={"1": [1], "2": [2]}
            ),
            patch(
                prefix + "prepare",
                side_effect=plans
            ),
            patch(
                prefix + "svc.approve_weights",
                side_effect=fail_second
            ),
        ):

            with self.assertRaises(ValidationError):

                commit(
                    user,
                    profile,
                    token,
                    "Uji rollback",
                    True
                )

        self.assertFalse(
            Group.objects.filter(
                name="BATCH_ROLLBACK_UAT"
            ).exists()
        )

    def test_stale_preview(self):

        user = SimpleNamespace(pk=1)
        profile = SimpleNamespace(pk=4)

        item = {
            "anchor": 1,
            "choice": "equal",
            "expected": "OLD",
            "preview": "PREVIEW",
        }

        token = issue_token(
            user, profile, [{"token_item": item}]
        )

        prefix = "corporate_risk.kri_weight_batch."

        with (
            patch(prefix + "require_permission"),
            patch(
                prefix + "load_groups",
                return_value={"1": [1]}
            ),
            patch(
                prefix + "prepare",
                return_value={
                    "token_item": {
                        **item,
                        "expected": "NEW"
                    }
                }
            ),
            patch(prefix + "svc.approve_weights") as approve,
        ):

            with self.assertRaises(ValidationError):

                commit(
                    user,
                    profile,
                    token,
                    "Uji perubahan data",
                    True
                )

            approve.assert_not_called()


# V2.8C.1 — actual database and HTTP integration

import re

from decimal import Decimal
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase

from . import kri_weight_batch as wb
from . import kri_takeout_state as take
from .kri_takeout_models import KRIWeightApproval, KRITakeOutEvent


class WeightBatchIntegrationTests(TestCase):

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
            nama="PT UAT Weight",
            kode="UATWEIGHT",
        )

        cls.profile = Profile.objects.create(
            judul="Profil UAT Bobot 2027",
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
            sasaran_korporat="UAT",
            peristiwa_risiko="Risiko UAT Bobot",
        )

        User = get_user_model()

        cls.mrk = User.objects.create_superuser(
            username="weight_batch_mrk",
            password=None,
        )

        cls.other_mrk = User.objects.create_superuser(
            username="weight_batch_other",
            password=None,
        )

        cls.outsider = User.objects.create_superuser(
            username="weight_batch_unauthorized",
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
        cls.other_mrk.groups.add(group)

        for i, (proposer, weight) in enumerate([
            ("BID KEU", "60"),
            ("BID KEU", "40"),
            ("UB BES", "30"),
            ("UB BES", "70"),
        ], 1):

            cls.KRI.objects.create(
                risk=risk,
                code=f"UAT-WEIGHT-{i}",
                proposer=proposer,
                domain="BU",
                category="UAT",
                indicator=f"Indikator UAT {i}",
                green=">=90%",
                yellow="80-<90%",
                red="<80%",
                frequency="Bulanan",
                pic="UAT",
                source_file="UAT",
                source_page=1,
                source_sha256=f"{i:064x}",
                source_notes={"weight_pct": weight},
                revision="R1",
                status="draft",
            )

    def groups(self):

        groups = wb.load_groups(
            self.mrk, self.profile
        )

        self.assertEqual(len(groups), 2)

        return groups

    def plan_token(self, choice="preserve"):

        plans = [
            wb.prepare(g, choice, self.mrk)
            for g in self.groups().values()
        ]

        return wb.issue_token(
            self.mrk, self.profile, plans
        )

    def source_snapshot(self):

        return list(
            self.KRI.objects.filter(
                risk__summary=self.profile
            ).order_by("pk").values()
        )

    def test_actual_approval_and_replay(self):

        original = self.source_snapshot()
        token = self.plan_token()

        self.assertEqual(
            KRIWeightApproval.objects.count(), 0
        )

        ids = wb.commit(
            self.mrk,
            self.profile,
            token,
            "UAT persetujuan bobot",
            True,
        )

        self.assertEqual(len(ids), 2)
        self.assertEqual(
            KRIWeightApproval.objects.count(), 2
        )

        for group in self.groups().values():

            approval, valid = take.approval(
                group[0], group
            )

            self.assertTrue(valid)
            self.assertEqual(
                approval.actor_id, self.mrk.pk
            )

            self.assertEqual(
                sum(
                    Decimal(str(v))
                    for v in approval.weights.values()
                ),
                Decimal("100.00"),
            )

            for row in group:
                self.assertEqual(
                    Decimal(str(take.effective(row))),
                    Decimal(str(take.source(row))),
                )

        self.assertEqual(
            self.source_snapshot(), original
        )

        with self.assertRaises(ValidationError):
            wb.commit(
                self.mrk,
                self.profile,
                token,
                "UAT replay",
                True,
            )

        self.assertEqual(
            KRIWeightApproval.objects.count(), 2
        )

    def test_missing_confirmation(self):

        with self.assertRaises(ValidationError):
            wb.commit(
                self.mrk,
                self.profile,
                self.plan_token(),
                "UAT tanpa konfirmasi",
                False,
            )

        self.assertEqual(
            KRIWeightApproval.objects.count(), 0
        )

    def test_wrong_actor_and_permission(self):

        token = self.plan_token()

        for user in (self.other_mrk, self.outsider):

            with self.assertRaises(PermissionDenied):
                wb.commit(
                    user,
                    self.profile,
                    token,
                    "UAT akses",
                    True,
                )

        self.assertEqual(
            KRIWeightApproval.objects.count(), 0
        )

    def test_expired_and_tampered_token(self):

        token = self.plan_token()

        with patch.object(wb, "MAX_AGE", -1):
            with self.assertRaises(ValidationError):
                wb.commit(
                    self.mrk,
                    self.profile,
                    token,
                    "UAT kedaluwarsa",
                    True,
                )

        with self.assertRaises(ValidationError):
            wb.commit(
                self.mrk,
                self.profile,
                token + "invalid",
                "UAT manipulasi token",
                True,
            )

        self.assertEqual(
            KRIWeightApproval.objects.count(), 0
        )

    def test_actual_stale_source(self):

        token = self.plan_token()

        row = self.KRI.objects.filter(
            risk__summary=self.profile
        ).first()

        self.KRI.objects.filter(pk=row.pk).update(
            source_notes={"weight_pct": "55"}
        )

        with self.assertRaises(ValidationError):
            wb.commit(
                self.mrk,
                self.profile,
                token,
                "UAT data berubah",
                True,
            )

        self.assertEqual(
            KRIWeightApproval.objects.count(), 0
        )

    def test_pending_takeout_and_workflow_lock(self):

        row = self.KRI.objects.filter(
            risk__summary=self.profile
        ).first()

        self.KRI.objects.filter(pk=row.pk).update(
            source_notes={
                "weight_pct": "60",
                "proposed_takeout": True,
            }
        )

        with self.assertRaises(ValidationError):
            self.plan_token()

        self.KRI.objects.filter(pk=row.pk).update(
            source_notes={"weight_pct": "60"}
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

        with self.assertRaises(ValidationError):
            self.plan_token()

        self.assertEqual(
            KRIWeightApproval.objects.count(), 0
        )

    def test_actual_approval_transaction_rollback(self):

        token = self.plan_token("equal")
        original = self.source_snapshot()
        real_approve = wb.svc.approve_weights
        calls = []

        def fail_second(*args, **kwargs):

            if calls:
                raise ValidationError(
                    "UAT kegagalan kelompok kedua"
                )

            result = real_approve(*args, **kwargs)

            calls.append(result.pk)

            self.assertTrue(
                KRIWeightApproval.objects.filter(
                    pk=result.pk
                ).exists()
            )

            return result

        with patch.object(
            wb.svc,
            "approve_weights",
            side_effect=fail_second,
        ):

            with self.assertRaises(ValidationError):
                wb.commit(
                    self.mrk,
                    self.profile,
                    token,
                    "UAT rollback",
                    True,
                )

        self.assertEqual(len(calls), 1)

        self.assertEqual(
            KRIWeightApproval.objects.count(), 0
        )

        self.assertEqual(
            self.source_snapshot(), original
        )

    def test_actual_dashboard_csrf_and_approval(self):

        from riskproject.admin_site import risk_admin_site
        from . import kri_kqr_views as kqr

        admin = risk_admin_site._registry[self.KRI]

        url = (
            kqr.route(admin, "weight_scenarios")
            + f"?profile={self.profile.pk}&batch=1"
        )

        client = Client(enforce_csrf_checks=True)

        client.force_login(self.outsider)

        self.assertEqual(
            client.get(url).status_code, 403
        )

        client.force_login(self.mrk)

        response = client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["total_kri"], 4
        )

        self.assertEqual(
            response.context["eligible"], 2
        )

        csrf = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"',
            response.content.decode()
        )

        self.assertIsNotNone(csrf)

        anchors = list(self.groups())

        payload = {
            "action": "simulate",
            "selected": anchors,
        }

        for pk in anchors:
            payload["mode_" + pk] = "preserve"

        self.assertEqual(
            client.post(url, payload).status_code,
            403,
        )

        payload["csrfmiddlewaretoken"] = csrf.group(1)

        response = client.post(url, payload)

        self.assertEqual(response.status_code, 200)

        token = response.context["approval_token"]

        self.assertTrue(token)

        self.assertEqual(
            KRIWeightApproval.objects.count(), 0
        )

        approved = client.post(
            url,
            {
                "action": "approve",
                "approval_token": token,
                "reason": "UAT HTTP approval",
                "confirm": "yes",
                "csrfmiddlewaretoken": csrf.group(1),
            },
        )

        self.assertEqual(
            approved.status_code, 302
        )

        self.assertEqual(
            KRIWeightApproval.objects.count(), 2
        )

        response = client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["approved"], 2
        )

        self.assertEqual(
            response.context["eligible"], 0
        )
