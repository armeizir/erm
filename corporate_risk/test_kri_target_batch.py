from types import SimpleNamespace
from django.test import SimpleTestCase

from .kri_quality import target_check
from .kri_target_batch import simulate_target


def row(target, green=">=85%"):
    return SimpleNamespace(
        green=green,
        source_notes={"target": target},
    )


class TargetBatchTests(SimpleTestCase):

    def test_missing_target(self):
        self.assertEqual(
            target_check(row(""))["reason"],
            "missing"
        )

    def test_target_inside(self):
        self.assertEqual(
            target_check(row("90%"))["reason"],
            "inside"
        )

    def test_target_outside(self):
        self.assertEqual(
            target_check(row("75%"))["reason"],
            "outside"
        )

    def test_mixed_unit(self):
        self.assertEqual(
            target_check(row("90"))["reason"],
            "manual"
        )

    def test_excluded_boundary(self):
        self.assertEqual(
            target_check(row("85%", ">85%"))["reason"],
            "outside"
        )

    def test_simulation_preserves_source(self):
        original = row("75%")

        result = simulate_target(
            original, "90%", "RKAP UAT"
        )

        self.assertEqual(
            result["after"]["reason"], "inside"
        )

        self.assertEqual(
            original.source_notes["target"], "75%"
        )

        self.assertEqual(original.green, ">=85%")

    def test_reference_required(self):
        with self.assertRaises(ValueError):
            simulate_target(
                row("75%"), "90%", ""
            )


import re

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase, RequestFactory, Client
from unittest.mock import patch, MagicMock


class TargetBatchAccessTests(TestCase):

    def test_unauthorized_access(self):
        from .kri_target_batch import dashboard

        request = RequestFactory().get("/")

        request.user = get_user_model().objects.create_user(
            username="target_unauthorized",
            is_staff=False,
        )

        with self.assertRaises(PermissionDenied):
            dashboard(None, request, [])

    def test_target_dashboard_and_csrf(self):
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

        user = get_user_model().objects.create_superuser(
            username="target_uat_admin",
            password=None,
        )

        client = Client(enforce_csrf_checks=True)
        client.force_login(user)

        model = apps.get_model(
            "corporate_risk", "CorporateKRIDraft"
        )

        admin = risk_admin_site._registry[model]

        url = (
            kqr.route(admin, "kqr")
            + f"?profile={profile.pk}&target_batch=1"
        )

        item = SimpleNamespace(
            pk=1,
            code="KRI-TARGET-UAT",
            proposer="KEU",
            domain="BU",
            status="draft",
            risk_id=1,
            risk=SimpleNamespace(no_risiko=1),
            indicator="Indikator UAT Target",
            green=">=85%",
            yellow="80-<85%",
            red="<80%",
            source_notes={
                "target_unit": "%",
                "target": "75%",
            },
            agreement_items=SimpleNamespace(
                all=lambda: []
            ),
        )

        qs = MagicMock()

        qs.prefetch_related.return_value \
            .order_by.return_value \
            .__getitem__.return_value = [item]

        prefix = "corporate_risk.kri_target_batch."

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

            response = client.get(url)

            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "KRI-TARGET-UAT")
            self.assertContains(response, "Di luar hijau")

            token = re.search(
                r'name="csrfmiddlewaretoken" value="([^"]+)"',
                response.content.decode()
            )

            self.assertIsNotNone(token)

            payload = {
                "selected": ["1"],
                "target_1": "90%",
                "reference_1": "RKAP UAT",
            }

            rejected = client.post(url, payload)

            self.assertEqual(
                rejected.status_code, 403
            )

            payload["csrfmiddlewaretoken"] = token.group(1)

            response = client.post(url, payload)

            self.assertEqual(
                response.status_code, 200
            )

            self.assertContains(
                response, "Hasil Simulasi Target"
            )

            self.assertEqual(
                response.context["simulations"][0]["after"]["reason"],
                "inside"
            )

            self.assertEqual(
                item.source_notes["target"], "75%"
            )

            self.assertEqual(item.green, ">=85%")

            with patch(
                prefix + "wf.can_edit",
                return_value=False
            ):
                locked = client.post(url, payload)

                self.assertEqual(
                    locked.status_code, 400
                )
