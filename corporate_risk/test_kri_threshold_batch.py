from types import SimpleNamespace

from django.test import SimpleTestCase

from .kri_threshold_batch import assess, simulate_domain


def make_row(green, yellow, red, unit="%"):
    return SimpleNamespace(
        green=green,
        yellow=yellow,
        red=red,
        source_notes={"target_unit": unit},
    )


class ThresholdBatchTests(SimpleTestCase):

    def test_overlap_proposal(self):
        row = make_row(
            ">=85%", "80-85%", "<80%"
        )

        result = assess(row)

        self.assertEqual(result["state"], "block")
        self.assertIsNotNone(result["proposal"])
        self.assertEqual(result["after"]["state"], "pass")

        self.assertEqual(row.yellow, "80-85%")

    def test_complex_requires_review(self):
        row = make_row(
            "Aman", "Perhatian", "Bahaya", "kategori"
        )

        result = assess(row)

        self.assertEqual(result["state"], "review")
        self.assertIsNone(result["proposal"])

    def test_missing_threshold(self):
        row = make_row("", "80-85%", "<80%")

        result = assess(row)

        self.assertEqual(result["state"], "block")
        self.assertIsNone(result["proposal"])

    def test_valid_numeric_domain(self):
        row = make_row(
            ">=85%", "80-<85%", "<80%"
        )

        result = simulate_domain(
            row, assess(row), "0", "100"
        )

        self.assertTrue(result["original_valid"])

    def test_reverse_domain(self):
        row = make_row(
            ">=85%", "80-<85%", "<80%"
        )

        with self.assertRaises(ValueError):
            simulate_domain(
                row, assess(row), "100", "0"
            )

    def test_missing_unit(self):
        row = make_row(
            ">=85%", "80-<85%", "<80%", ""
        )

        with self.assertRaises(ValueError):
            simulate_domain(
                row, assess(row), "0", "100"
            )


class ThresholdDirectionTests(SimpleTestCase):

    def test_higher_better(self):
        from .kri_threshold_batch import infer_direction
        row = make_row(
            ">=85%", "80-<85%", "<80%"
        )
        self.assertEqual(
            infer_direction(row), "higher"
        )

    def test_lower_better(self):
        from .kri_threshold_batch import infer_direction
        row = make_row(
            "<=10", ">10 dan <=20", ">20", "hari"
        )
        self.assertEqual(
            infer_direction(row), "lower"
        )

    def test_unknown_direction(self):
        from .kri_threshold_batch import infer_direction
        row = make_row(
            "Normal", "Perhatian", "Bahaya", "kategori"
        )
        self.assertEqual(
            infer_direction(row), "unknown"
        )

    def test_group_domain(self):
        from .kri_threshold_batch import simulate_group

        row = make_row(
            ">=85%", "80-<85%", "<80%"
        )
        row.code = "TEST-01"

        item = {
            **assess(row),
            "row": row,
            "unit": "%",
            "direction": "higher",
        }

        result = simulate_group(
            [item], "%", "higher", "0", "100"
        )

        self.assertEqual(len(result), 1)
        self.assertTrue(
            result[0]["result"]["original_valid"]
        )

    def test_group_excludes_other_units(self):
        from .kri_threshold_batch import simulate_group

        with self.assertRaises(ValueError):
            simulate_group(
                [], "bulan", "higher", "0", "100"
            )


from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase, RequestFactory
from unittest.mock import patch, MagicMock


class ThresholdBatchAccessTests(TestCase):

    def test_unauthorized_access(self):
        from .kri_threshold_batch import dashboard

        request = RequestFactory().get("/")
        request.user = get_user_model().objects.create_user(
            username="threshold_unauthorized",
            is_staff=False,
        )

        with self.assertRaises(PermissionDenied):
            dashboard(None, request, [])

    def test_dashboard_and_group_simulation(self):
        from riskproject.admin_site import risk_admin_site
        from . import kri_kqr_views as kqr

        Profile = apps.get_model(
            "risk", "ProfilRisikoKorporatSummary"
        )

        profile = Profile.objects.create(
            judul="UAT Profil Risiko 2027",
            tahun=2027,
            nama_perusahaan="PT PLN Batam",
            kode_perusahaan="PLNB",
            status="draft",
        )

        User = get_user_model()

        user = User.objects.create_superuser(
            username="threshold_uat_admin",
            password=None,
        )

        self.client.force_login(user)

        prefix = "corporate_risk.kri_threshold_batch."

        model = apps.get_model(
            "corporate_risk", "CorporateKRIDraft"
        )

        admin = risk_admin_site._registry[model]

        url = kqr.route(admin, "kqr")

        row = SimpleNamespace(
            pk=1,
            code="KRI-UAT-01",
            proposer="KEU",
            domain="BU",
            status="draft",
            risk_id=1,
            risk=SimpleNamespace(no_risiko=1),
            indicator="Indikator UAT",
            green=">=85%",
            yellow="80-<85%",
            red="<80%",
            source_notes={"target_unit": "%"},
            agreement_items=SimpleNamespace(
                all=lambda: []
            ),
        )

        qs = MagicMock()

        qs.prefetch_related.return_value \
            .order_by.return_value \
            .__getitem__.return_value = [row]

        with (
            patch(
                "corporate_risk.kri_profile_scope.filter_request",
                return_value=qs
            ),
            patch(
                "corporate_risk.kri_profile_scope.request_profile",
                return_value=profile
            ),
            patch(
                prefix + "take.excluded",
                return_value=False
            ),
            patch(
                prefix + "wf.can_edit",
                return_value=True
            ),
        ):
            params = {
                "profile": profile.pk,
                "threshold_batch": "1",
            }

            response = self.client.get(url, params)

            self.assertEqual(response.status_code, 200)

            self.assertContains(
                response, "Batch Domain Simulation"
            )

            self.assertContains(response, "KRI-UAT-01")

            params.update({
                "group_run": "1",
                "group_unit": "%",
                "group_direction": "higher",
                "group_low": "0",
                "group_high": "100",
                "confirm_domain": "yes",
            })

            response = self.client.get(url, params)

            self.assertEqual(response.status_code, 200)

            self.assertContains(
                response, "Hasil Simulasi Kelompok"
            )

            self.assertContains(response, "Valid")
