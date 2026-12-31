from io import BytesIO
from unittest.mock import patch

from django.test import SimpleTestCase

from openpyxl import load_workbook

from . import kri_bpo_readiness as bpo


class BPOReadinessTests(SimpleTestCase):

    def test_percentage(self):
        self.assertEqual(
            bpo.pct(32, 43),
            74.42,
        )

    def test_zero_denominator(self):
        self.assertEqual(
            bpo.pct(0, 0),
            0.0,
        )

    def test_ranking_exact_ratio(self):
        rows = [
            {"bpo": "AGA", "without_blocker": 8, "total": 17},
            {"bpo": "K3L", "without_blocker": 14, "total": 19},
            {"bpo": "INFRA", "without_blocker": 32, "total": 43},
        ]

        result = bpo.rank_items(rows)

        self.assertEqual(
            [r["bpo"] for r in result],
            ["INFRA", "K3L", "AGA"],
        )

    def test_equal_ranking(self):
        rows = [
            {"bpo": "BES", "without_blocker": 0, "total": 27},
            {"bpo": "KEU", "without_blocker": 0, "total": 24},
        ]

        result = bpo.rank_items(rows)

        self.assertEqual(
            [r["rank"] for r in result],
            [1, 1],
        )

    def test_independent_readiness_indicators(self):
        result = bpo.new_metrics()

        result.update(
            total=10,
            document_complete=8,
            without_blocker=6,
            without_findings=2,
            ba_recorded=1,
        )

        bpo.add_percentages(result)

        self.assertEqual(result["document_pct"], 80)
        self.assertEqual(result["quality_pct"], 60)
        self.assertEqual(result["verified_quality_pct"], 20)
        self.assertEqual(result["ba_pct"], 10)

    def test_empty_report(self):
        report = bpo.build_report([], 2027, set())

        self.assertEqual(
            report["totals"]["total"], 0
        )

        self.assertEqual(report["items"], [])

    def test_export_valid_xlsx(self):
        item = {
            **bpo.new_metrics(),
            "rank": 1,
            "bpo": "INFRA",
            "total": 43,
            "without_blocker": 32,
        }

        bpo.add_percentages(item)

        raw = bpo.export_xlsx({
            "items": [item],
            "issues": [],
        })

        workbook = load_workbook(
            BytesIO(raw),
            read_only=True,
        )

        try:
            sheet = workbook["Readiness BPO"]

            self.assertEqual(sheet["B2"].value, "INFRA")
            self.assertEqual(sheet["C2"].value, 43)
            self.assertEqual(sheet["F2"].value, 74.42)

            self.assertIn(
                "Temuan per BPO", workbook.sheetnames
            )

        finally:
            workbook.close()

    def test_export_formula_protection(self):
        item = {
            **bpo.new_metrics(),
            "rank": 1,
            "bpo": "=1+1",
        }

        bpo.add_percentages(item)

        raw = bpo.export_xlsx({
            "items": [item],
            "issues": [],
        })

        workbook = load_workbook(BytesIO(raw))

        try:
            cell = workbook["Readiness BPO"]["B2"]

            self.assertNotEqual(cell.data_type, "f")

        finally:
            workbook.close()


from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import Client, RequestFactory, TestCase

from riskproject.admin_site import risk_admin_site

from .models import CorporateKRIDraft
from . import kri_unit_apply as unit
from . import kri_target_apply as target
from . import kri_takeout_state as take
from . import kri_workflow_views as workflow_views
from . import kri_readiness_views as readiness
from . import kri_kqr_views as kqr
from . import test_kri_target_apply as fixtures
from .kri_quality import severity_checks


class BPOReadinessIntegrationTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        fixtures.TargetApplyIntegrationTests.setUpTestData.__func__(
            cls
        )

    def setUp(self):
        self.admin_site_model = (
            risk_admin_site._registry[CorporateKRIDraft]
        )

        self.factory = RequestFactory()
        self.actor = None

        for user in get_user_model().objects.filter(
            is_active=True,
            is_staff=True,
            is_superuser=True,
        ):
            request = self.factory.get("/")
            request.user = user

            if unit.permitted(
                self.admin_site_model,
                request,
            ):
                self.actor = user
                break

        self.assertIsNotNone(
            self.actor,
            "Fixture MRK tidak ditemukan.",
        )

        profiles = {}

        for row in CorporateKRIDraft.objects.select_related(
            "risk__summary"
        ):
            profiles[
                row.risk.summary_id
            ] = row.risk.summary

        self.profile = None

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
            "Fixture membutuhkan dua KRI aktif.",
        )

        self.alpha = "UAT BPO ALPHA"
        self.beta = "UAT BPO BETA"

        CorporateKRIDraft.objects.filter(
            pk=self.selected[0].pk
        ).update(proposer=self.alpha)

        CorporateKRIDraft.objects.filter(
            pk=self.selected[1].pk
        ).update(proposer=self.beta)

        self.base = kqr.route(
            self.admin_site_model, "kqr"
        )

        self.url = (
            self.base
            + f"?profile={self.profile.pk}"
            + "&bpo_readiness=1"
        )

        self.client.force_login(self.actor)

    def rows(self):
        return target.scope_rows(
            self.actor,
            self.profile,
        )

    def snapshot(self):
        return {
            row.pk: target.fingerprint(row)
            for row in self.rows()
        }

    def test_actual_dashboard_matches_quality_engine(self):
        before = self.snapshot()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        report = response.context["report"]

        rows = self.rows()

        active = [
            row for row in rows
            if not take.excluded(row)
        ]

        expected_without_blocker = sum(
            not any(
                check["state"] == "block"
                for check in severity_checks(
                    row, rows
                )["checks"]
            )
            for row in active
        )

        self.assertEqual(
            report["totals"]["total"],
            len(active),
        )

        self.assertEqual(
            report["totals"]["without_blocker"],
            expected_without_blocker,
        )

        self.assertEqual(
            sum(
                item["total"]
                for item in report["items"]
            ),
            len(active),
        )

        names = {
            item["bpo"]
            for item in report["items"]
        }

        self.assertIn(self.alpha, names)
        self.assertIn(self.beta, names)

        self.assertEqual(
            self.snapshot(),
            before,
        )

    def test_actual_excel_matches_dashboard(self):
        before = self.snapshot()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        items = response.context["report"]["items"]

        downloaded = self.client.get(
            self.url + "&export=xlsx"
        )

        self.assertEqual(
            downloaded.status_code, 200
        )

        self.assertIn(
            "spreadsheetml.sheet",
            downloaded["Content-Type"],
        )

        workbook = load_workbook(
            BytesIO(downloaded.content),
            read_only=True,
        )

        try:
            summary = workbook["Readiness BPO"]

            values = list(
                summary.iter_rows(values_only=True)
            )

            header = values[0]

            actual = {
                row[1]: dict(zip(header, row))
                for row in values[1:]
            }

            for item in items:
                record = actual[item["bpo"]]

                self.assertEqual(
                    record["Total KRI"],
                    item["total"],
                )

                self.assertEqual(
                    record["Quality readiness (%)"],
                    item["quality_pct"],
                )

            self.assertEqual(
                actual["TOTAL"]["Total KRI"],
                response.context["report"]["totals"][
                    "total"
                ],
            )

            self.assertIn(
                "Informasi", workbook.sheetnames
            )

        finally:
            workbook.close()

        self.assertEqual(
            self.snapshot(),
            before,
        )

    def test_bpo_scope_and_excel_protection(self):
        user = get_user_model().objects.create_user(
            username="uat-bpo-readiness-alpha",
            password=None,
            is_staff=True,
        )

        group, _ = Group.objects.get_or_create(
            name=self.alpha
        )

        user.groups.add(group)

        permission = Permission.objects.get(
            content_type__app_label="corporate_risk",
            codename="submit_kri_review",
        )

        user.user_permissions.add(permission)

        scoped = workflow_views.scope(user).filter(
            risk__summary_id=self.profile.pk
        )

        self.assertTrue(scoped.exists())

        self.assertEqual(
            set(
                scoped.values_list(
                    "proposer", flat=True
                )
            ),
            {self.alpha},
        )

        client = Client()
        client.force_login(user)

        response = client.get(
            self.url + "&proposer=" + self.beta
        )

        self.assertEqual(response.status_code, 200)

        report = response.context["report"]

        self.assertEqual(
            {
                item["bpo"]
                for item in report["items"]
            },
            {self.alpha},
        )

        self.assertEqual(
            report["totals"]["total"],
            1,
        )

        self.assertFalse(
            report["items"][0]["unit_url"]
        )

        exported = client.get(
            self.url
            + "&export=xlsx&proposer="
            + self.beta
        )

        self.assertEqual(
            exported.status_code,
            200,
        )

        workbook = load_workbook(
            BytesIO(exported.content),
            read_only=True,
        )

        try:
            rows = list(
                workbook["Readiness BPO"].iter_rows(
                    values_only=True
                )
            )

            names = {
                row[1]
                for row in rows[1:]
            }

            self.assertEqual(
                names,
                {self.alpha, "TOTAL"},
            )

            self.assertNotIn(self.beta, names)

        finally:
            workbook.close()

    def test_unprivileged_staff_denied(self):
        user = get_user_model().objects.create_user(
            username="uat-bpo-no-permission",
            password=None,
            is_staff=True,
        )

        self.client.force_login(user)

        response = self.client.get(self.url)

        self.assertIn(
            response.status_code,
            (302, 403),
        )

    def test_post_not_allowed(self):
        before = self.snapshot()

        response = self.client.post(self.url)

        self.assertEqual(
            response.status_code,
            405,
        )

        self.assertEqual(
            self.snapshot(),
            before,
        )

    def test_invalid_sort(self):
        response = self.client.get(
            self.url + "&sort=invalid"
        )

        self.assertEqual(
            response.status_code,
            400,
        )

    def test_database_query_only_render(self):
        self.assertEqual(
            connection.vendor,
            "sqlite",
        )

        before = self.snapshot()

        request = self.factory.get(
            self.url
        )

        request.user = self.actor
        request.session = {}

        request.current_app = (
            risk_admin_site.name
        )

        with connection.cursor() as c:
            c.execute("PRAGMA query_only")
            original = c.fetchone()[0]

            c.execute("PRAGMA query_only=ON")

        try:
            response = readiness.dashboard(
                self.admin_site_model,
                request,
            )

            self.assertEqual(
                response.status_code,
                200,
            )

            self.assertIn(
                b"Ranking Quality Readiness",
                response.content,
            )

        finally:
            with connection.cursor() as c:
                c.execute(
                    f"PRAGMA query_only={int(original)}"
                )

        self.assertEqual(
            self.snapshot(),
            before,
        )
