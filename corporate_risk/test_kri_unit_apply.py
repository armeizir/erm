from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from . import kri_unit_apply as unit


class UnitReviewTests(SimpleTestCase):

    def row(self, green, yellow, red):
        return SimpleNamespace(
            indicator="Realisasi indikator",
            green=green,
            yellow=yellow,
            red=red,
            source_notes={},
        )

    def test_percent_recommendation(self):
        row = self.row(">=90%", "80%-89%", "<80%")
        self.assertEqual(
            unit.recommendation(row)["value"],
            "%",
        )

    def test_explicit_day_recommendation(self):
        row = self.row("<=3 hari", "4-5 hari", ">5 hari")
        self.assertEqual(
            unit.recommendation(row)["value"],
            "hari",
        )

    def test_ambiguous_recommendation(self):
        row = self.row("Baik", "Sedang", "Buruk")
        self.assertEqual(
            unit.recommendation(row)["value"],
            "",
        )

    def test_mixed_units_require_review(self):
        row = self.row(">=90%", "80 hari", "<80%")
        with self.assertRaises(ValidationError):
            unit.validate_unit(row, "%")

    def test_percent_unit_mismatch(self):
        row = self.row(">=90%", "80%-89%", "<80%")
        with self.assertRaises(ValidationError):
            unit.validate_unit(row, "MW")

    def test_manual_unit_with_no_explicit_evidence(self):
        row = self.row(">=90", "80-89", "<80")
        self.assertEqual(
            unit.validate_unit(row, "MW"),
            "MW",
        )

    def test_unit_normalization(self):
        self.assertEqual(unit.normalize_unit("persen"), "%")
        self.assertEqual(unit.normalize_unit("mwh"), "MWh")

    def test_empty_unit_rejected(self):
        with self.assertRaises(ValidationError):
            unit.normalize_unit("")


from copy import deepcopy
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory, TestCase

from riskproject.admin_site import risk_admin_site

from .models import CorporateKRIDraft
from . import test_kri_target_apply as fixtures
from . import kri_target_apply as target
from . import kri_takeout_state as take
from . import kri_kqr_views as kqr


class UnitApprovalIntegrationTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        fixtures.TargetApplyIntegrationTests.setUpTestData.__func__(
            cls
        )

    def setUp(self):
        self.unit_admin = risk_admin_site._registry[
            CorporateKRIDraft
        ]

        self.factory = RequestFactory()

        self.actor = None

        for user in get_user_model().objects.filter(
            is_active=True,
            is_staff=True,
            is_superuser=True,
        ):
            request = self.factory.get("/")
            request.user = user

            if unit.permitted(self.unit_admin, request):
                self.actor = user
                break

        self.assertIsNotNone(
            self.actor,
            "Fixture MRK berwenang tidak ditemukan.",
        )

        self.request = self.factory.post("/")
        self.request.user = self.actor

        profiles = {}

        for row in CorporateKRIDraft.objects.select_related(
            "risk__summary"
        ):
            profiles[row.risk.summary_id] = row.risk.summary

        self.profile = None
        self.selected = []

        for profile in profiles.values():
            candidates = []

            for row in target.scope_rows(
                self.actor, profile
            ):
                if take.excluded(row):
                    continue

                try:
                    target.guard(row)
                except ValidationError:
                    continue

                candidates.append(row)

            if len(candidates) >= 2:
                self.profile = profile
                self.selected = candidates[:2]
                break

        self.assertIsNotNone(
            self.profile,
            "Fixture membutuhkan minimal dua KRI editable."
        )

        for row in self.selected:
            notes = deepcopy(row.source_notes or {})

            notes["target_unit"] = ""
            notes["target"] = ""

            notes.pop("target_unit_reference", None)
            notes.pop("threshold_domain", None)

            for key in list(notes):
                normalized = str(key).casefold()

                if (
                    "domain" in normalized
                    and "approv" in normalized
                ):
                    notes.pop(key, None)

            CorporateKRIDraft.objects.filter(
                pk=row.pk
            ).update(
                source_notes=notes,
                green=">=90%",
                yellow="80%-89%",
                red="<80%",
            )

            row.refresh_from_db()

        self.row = self.selected[0]

        self.entries = [
            {
                "id": str(row.pk),
                "unit": "%",
                "reference": "Konfirmasi satuan BPO - fixture UAT",
            }
            for row in self.selected
        ]

    def snapshot(self):
        return {
            row.pk: kqr.token(row)
            for row in target.scope_rows(
                self.actor, self.profile
            )
        }

    def simulate(self, entries=None):
        return unit.preview(
            self.unit_admin,
            self.request,
            self.profile,
            entries if entries is not None else self.entries,
        )

    def approve(self, token, confirmed=True):
        return unit.commit(
            self.unit_admin,
            self.request,
            self.profile,
            token,
            "Persetujuan MRK untuk UAT",
            confirmed,
        )

    def test_preview_is_read_only(self):
        before = self.snapshot()

        simulated = self.simulate()

        self.assertEqual(len(simulated["plans"]), 2)
        self.assertTrue(simulated["token"])
        self.assertEqual(self.snapshot(), before)

    def test_actual_save_and_audit(self):
        before_fields = deepcopy(
            kqr.snapshot(self.row)
        )

        before_notes = deepcopy(self.row.source_notes)

        simulated = self.simulate(
            self.entries[:1]
        )

        result = self.approve(simulated["token"])

        self.assertEqual(result["count"], 1)

        self.row.refresh_from_db()

        notes = self.row.source_notes

        self.assertEqual(notes["target_unit"], "%")

        self.assertEqual(
            notes["target_unit_reference"],
            self.entries[0]["reference"],
        )

        history = notes["draft_history"][-1]

        self.assertEqual(
            history["source"],
            "batch_unit_apply",
        )

        self.assertEqual(
            history["actor_id"],
            self.actor.pk,
        )

        self.assertEqual(
            history["batch_id"],
            result["batch_id"],
        )

        self.assertEqual(
            before_fields | {"target_unit": "%"},
            kqr.snapshot(self.row),
        )

        allowed = {
            "target_unit",
            "target_unit_reference",
            "draft_history",
            "draft_revision",
        }

        self.assertEqual(
            {
                k: v for k, v in before_notes.items()
                if k not in allowed
            },
            {
                k: v for k, v in notes.items()
                if k not in allowed
            },
        )

        self.selected[1].refresh_from_db()

        self.assertEqual(
            self.selected[1].source_notes["target_unit"],
            "",
        )

    def test_replay_rejected(self):
        simulated = self.simulate()

        self.approve(simulated["token"])

        after = self.snapshot()

        with self.assertRaises(ValidationError):
            self.approve(simulated["token"])

        self.assertEqual(self.snapshot(), after)

    def test_stale_data_rejected(self):
        simulated = self.simulate()

        CorporateKRIDraft.objects.filter(
            pk=self.row.pk
        ).update(
            review_notes="Perubahan setelah simulasi"
        )

        before = self.snapshot()

        with self.assertRaises(ValidationError):
            self.approve(simulated["token"])

        self.assertEqual(self.snapshot(), before)

    def test_reference_required(self):
        before = self.snapshot()

        entries = [
            dict(self.entries[0], reference="")
        ]

        with self.assertRaises(ValidationError):
            self.simulate(entries)

        self.assertEqual(self.snapshot(), before)

    def test_confirmation_required(self):
        simulated = self.simulate()

        before = self.snapshot()

        with self.assertRaises(ValidationError):
            self.approve(
                simulated["token"],
                confirmed=False,
            )

        self.assertEqual(self.snapshot(), before)

    def test_locked_row_rejected(self):
        from .kri_workflow_models import KRIReviewWorkflow
        from . import kri_workflow as wf

        KRIReviewWorkflow.objects.update_or_create(
            kri=self.row,
            defaults={
                "state": "submitted",
                "subject_hash": wf.subject(self.row),
                "submitter": self.actor,
                "reviewer": None,
            },
        )

        self.row.refresh_from_db()

        self.assertEqual(self.row.status, "draft")

        self.assertFalse(wf.can_edit(self.row))

        before = self.snapshot()

        with self.assertRaises(ValidationError):
            self.simulate(self.entries[:1])

        self.assertEqual(self.snapshot(), before)

        self.assertEqual(
            KRIReviewWorkflow.objects.get(
                kri=self.row
            ).state,
            "submitted",
        )

    def test_unprivileged_staff_rejected(self):
        user = get_user_model().objects.create_user(
            username="unit-review-unauthorized",
            password=None,
            is_staff=True,
        )

        request = self.factory.post("/")
        request.user = user

        with self.assertRaises(PermissionDenied):
            unit.preview(
                self.unit_admin,
                request,
                self.profile,
                self.entries,
            )

    def test_actual_atomic_rollback(self):
        simulated = self.simulate()

        before = self.snapshot()

        original_persist = unit.persist

        calls = []

        def fail_second(plan, user, reason, batch_id):
            calls.append(plan["row"].pk)

            if len(calls) == 2:
                raise ValidationError(
                    "Simulasi kegagalan transaksi kedua."
                )

            return original_persist(
                plan, user, reason, batch_id
            )

        with patch.object(
            unit, "persist",
            side_effect=fail_second
        ):
            with self.assertRaises(ValidationError):
                self.approve(simulated["token"])

        self.assertEqual(len(calls), 2)

        self.assertEqual(self.snapshot(), before)

    def test_dashboard_and_csrf(self):
        client = Client(enforce_csrf_checks=True)

        client.force_login(self.actor)

        url = (
            kqr.route(self.unit_admin, "kqr")
            + f"?profile={self.profile.pk}&unit_apply=1"
        )

        before = self.snapshot()

        response = client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            "Batch Unit Review",
        )

        self.assertContains(
            response,
            self.row.code,
        )

        payload = {
            "action": "simulate",
            "selected": [str(self.row.pk)],
            f"unit_{self.row.pk}": "%",
            f"reference_{self.row.pk}": "Referensi UAT",
        }

        rejected = client.post(url, payload)

        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(self.snapshot(), before)

        payload["csrfmiddlewaretoken"] = (
            client.cookies["csrftoken"].value
        )

        simulated = client.post(url, payload)

        self.assertEqual(simulated.status_code, 200)

        self.assertContains(
            simulated,
            "Setujui dan Simpan Batch",
        )

        self.assertEqual(self.snapshot(), before)

        token = simulated.context["simulation"]["token"]

        saved = client.post(url, {
            "action": "commit",
            "approval_token": token,
            "reason": "Persetujuan MRK UAT HTTP",
            "confirm": "yes",
            "csrfmiddlewaretoken":
                client.cookies["csrftoken"].value,
        })

        self.assertEqual(saved.status_code, 200)

        self.row.refresh_from_db()

        self.assertEqual(
            self.row.source_notes["target_unit"],
            "%",
        )

        self.assertContains(
            saved,
            "satuan KRI berhasil disimpan",
        )
