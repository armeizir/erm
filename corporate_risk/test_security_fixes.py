from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from masterdata.models import MasterBUMN, PeriodeLaporan, TahunBuku
from risk.models import ProfilRisikoKorporatItem, ProfilRisikoKorporatSummary

from corporate_risk.models import MultiMetricMonteCarloResult

User = get_user_model()


class MultiMetricAdminFixtureMixin:
    @classmethod
    def setUpTestData(cls):
        bumn = MasterBUMN.objects.create(nama="PT Sec", kode="SEC")
        summary = ProfilRisikoKorporatSummary.objects.create(judul="Sec", tahun=2026)
        item = ProfilRisikoKorporatItem.objects.create(
            summary=summary, no_item=1, no_risiko=1, bumn=bumn,
            sasaran_korporat="S", peristiwa_risiko="P",
        )
        year = TahunBuku.objects.create(tahun=2026)
        period = PeriodeLaporan.objects.create(
            tahun_buku=year, kode_periode="2026-01", nama_periode="Jan",
            jenis_periode="bulanan", tanggal_mulai=date(2026, 1, 1),
            tanggal_selesai=date(2026, 1, 31),
        )
        cls.result = MultiMetricMonteCarloResult.objects.create(
            corporate_risk_item=item, forecast_periode=period,
        )
        cls.superuser = User.objects.create_superuser("su", "su@example.com", "x")

    def _staff(self, name, *codenames):
        user = User.objects.create_user(name, password="x", is_staff=True)
        for codename in codenames:
            user.user_permissions.add(Permission.objects.get(
                content_type__app_label="corporate_risk", codename=codename))
        return user

    def _url(self, name, *args):
        return reverse(f"risk_admin:corporate_risk_multimetricmontecarloresult_{name}", args=args)


class MultiMetricPermissionTests(MultiMetricAdminFixtureMixin, TestCase):
    @patch("corporate_risk.admin.render_multi_metric_pdf", return_value=b"%PDF-1.4")
    def test_monte_carlo_pdf_requires_view_permission(self, _render):
        url = self._url("export_pdf", self.result.pk)
        self.client.force_login(self._staff("noperm"))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self._staff("viewer", "view_multimetricmontecarloresult"))
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(url).status_code, 200)

    @patch("corporate_risk.admin.generate_rule_based_ai_insight_for_multi_metric_result")
    def test_ai_insight_view_and_generate_permissions(self, provider):
        url = reverse("risk_admin:corporate_risk_generate_ai_insight_multi_metric",
                      args=[self.result.pk])
        provider.return_value.pk = 1
        self.client.force_login(self._staff("noperm"))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {}).status_code, 403)
        self.client.force_login(self._staff("viewer", "view_multimetricmontecarloresult"))
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {}).status_code, 403)
        provider.assert_not_called()
        self.client.force_login(self._staff("editor", "change_multimetricmontecarloresult"))
        self.assertEqual(self.client.post(url, {}).status_code, 302)
        provider.assert_called_once()

    def test_add_requires_model_permission(self):
        url = self._url("add")
        self.client.force_login(self._staff("noperm"))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {}).status_code, 403)
        self.client.force_login(self._staff("adder", "add_multimetricmontecarloresult"))
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(url).status_code, 200)


class GrantAddMigrationTests(TestCase):
    def test_change_holder_groups_get_add_permission(self):
        import importlib
        from django.apps import apps
        from django.contrib.auth.models import Group

        mod = importlib.import_module(
            "corporate_risk.migrations.0024_grant_add_multimetric_to_change_groups")
        change = Permission.objects.get(codename="change_multimetricmontecarloresult")
        add = Permission.objects.get(codename="add_multimetricmontecarloresult")
        holder, other = Group.objects.create(name="h"), Group.objects.create(name="o")
        holder.permissions.add(change)
        mod.grant_add_to_change_holders(apps, None)
        self.assertIn(add, holder.permissions.all())
        self.assertNotIn(add, other.permissions.all())

    def test_direct_change_holders_get_add_permission(self):
        import importlib
        from django.apps import apps

        mod = importlib.import_module(
            "corporate_risk.migrations.0024_grant_add_multimetric_to_change_groups")
        change = Permission.objects.get(codename="change_multimetricmontecarloresult")
        add = Permission.objects.get(codename="add_multimetricmontecarloresult")
        holder = User.objects.create_user("direct", is_staff=True)
        other = User.objects.create_user("plain", is_staff=True)
        holder.user_permissions.add(change)
        mod.grant_add_to_change_holders(apps, None)
        self.assertIn(add, holder.user_permissions.all())
        self.assertNotIn(add, other.user_permissions.all())


class SnapshotEscapingTests(MultiMetricAdminFixtureMixin, TestCase):
    NAME = "<img src=x onerror=1>"
    UNIT = "R&D <Unit> Ü"

    def _result(self):
        metric = {
            "metric_name": self.NAME, "unit": self.UNIT, "direction": "<b>d</b>",
            "weight": 1, "weight_ratio": 1, "mean_score": 5, "p80_score": 6,
        }
        r = self.result
        r.metric_snapshot = {"metrics": [metric]}
        r.simulation_snapshot = {
            "history_rows": [{
                "periode": "<i>p</i>", "tanggal": "<i>t</i>", "actual_score": 1,
                "metric_values": [{"metric_name": self.NAME, "actual": 1}],
            }],
            "projection_rows": [{
                "bulan": "<i>b</i>", "mean_score": 1, "dominant_metric": self.NAME,
            }],
            "target_projection_rows": [{
                "bulan": "<i>b</i>", "metric_name": self.NAME, "forecast_median": 1,
            }],
            "target_analysis": {"recommendation": "<img src=x onerror=1>"},
        }
        r.status_hasil = "<u>s</u>"
        return r

    def test_snapshot_strings_escaped(self):
        from riskproject.admin_site import risk_admin_site
        from corporate_risk.admin import MultiMetricMonteCarloResultAdmin

        ma = MultiMetricMonteCarloResultAdmin(MultiMetricMonteCarloResult, risk_admin_site)
        r = self._result()
        outputs = {
            name: str(getattr(ma, name)(r))
            for name in (
                "multi_metric_history_rows_html",
                "multi_metric_projection_rows_html",
                "metric_contribution_html",
                "metric_snapshot_html",
                "executive_summary_html",
                "mitigation_recommendation_html",
            )
        }
        for name, html in outputs.items():
            self.assertNotIn("<img", html, name)
            self.assertNotIn("<i>", html, name)
            self.assertNotIn("<u>", html, name)
        self.assertIn("&lt;img", outputs["multi_metric_history_rows_html"])
        self.assertIn("&lt;img", outputs["multi_metric_projection_rows_html"])
        self.assertIn("&lt;img", outputs["metric_contribution_html"])
        snap = outputs["metric_snapshot_html"]
        self.assertIn("&lt;img", snap)
        self.assertEqual(snap.count("R&amp;D &lt;Unit&gt; Ü"), 1)
        self.assertNotIn("&amp;amp;", snap)
        self.assertIn("&lt;img", outputs["mitigation_recommendation_html"])
        self.assertIn("&lt;img", outputs["executive_summary_html"])


class AIInsightBudgetTests(MultiMetricAdminFixtureMixin, TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    @patch("corporate_risk.admin.generate_rule_based_ai_insight_for_multi_metric_result")
    def test_ai_insight_budget_shared_across_workers(self, provider):
        from django.conf import settings
        from django.core.cache import cache

        self.assertEqual(
            settings.CACHES["default"]["BACKEND"],
            "django.core.cache.backends.db.DatabaseCache",
        )
        provider.return_value.pk = 1
        url = reverse("risk_admin:corporate_risk_generate_ai_insight_multi_metric",
                      args=[self.result.pk])
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.post(url, {}).status_code, 302)
        provider.assert_called_once()
        # A second worker has no shared memory with the first: the budget is
        # visible only through the configured cache backend.
        self.assertFalse(cache.add(f"corp-ai-insight:{self.superuser.pk}", True, timeout=60))
        response = self.client.post(url, {})
        provider.assert_called_once()
        self.assertEqual(response.status_code, 302)
        from django.contrib.messages import get_messages
        self.assertIn("Tunggu 60 detik",
                      [str(m) for m in get_messages(response.wsgi_request)][-1])


class PdfParagraphTests(TestCase):
    def test_pdf_paragraph_escapes_text(self):
        from reportlab.lib.styles import getSampleStyleSheet
        from corporate_risk import pdf_reports

        styles = getSampleStyleSheet()
        styles.add(styles["BodyText"].clone("Body"))
        para = pdf_reports._p(styles, "R&D <b>x</b> Ü")
        self.assertEqual(para.text, "R&amp;D &lt;b&gt;x&lt;/b&gt; Ü")
        marked = pdf_reports._p_markup(styles, "<b>Perlakuan</b>")
        self.assertEqual(marked.text, "<b>Perlakuan</b>")
        src = open(pdf_reports.__file__, encoding="utf-8").read()
        self.assertEqual(src.count("_p_markup(styles, "), 4)  # definition + 3 constants


class KorporatSnapshotEscapingTests(MultiMetricAdminFixtureMixin, TestCase):
    def test_korporat_builders_escape_strings(self):
        from riskproject.admin_site import risk_admin_site
        from corporate_risk.admin import MonteCarloKorporatResultAdmin
        from corporate_risk.models import MonteCarloKorporatResult

        r = MonteCarloKorporatResult(
            corporate_risk_item=self.result.corporate_risk_item,
            forecast_periode=self.result.forecast_periode,
            metric_name="<img src=x onerror=1> R&D",
            history_snapshot=[{"periode": "<i>p</i>", "tanggal": "<i>t</i>"}],
            simulation_snapshot={"projection_rows": [{"bulan": "<i>b</i>"}]},
        )
        ma = MonteCarloKorporatResultAdmin(MonteCarloKorporatResult, risk_admin_site)
        for name in ("history_snapshot_html", "projection_rows_html", "narasi_analisis_html"):
            html = str(getattr(ma, name)(r))
            self.assertNotIn("<img", html, name)
            self.assertNotIn("<i>", html, name)
        narasi = str(ma.narasi_analisis_html(r))
        self.assertEqual(narasi.count("&lt;img src=x onerror=1&gt; R&amp;D"), 3)
        self.assertNotIn("&amp;amp;", narasi)


class MonteCarloLimitTests(SimpleTestCase):
    # R1-N03 / R3-N01 / C12: at most 100,000 trials and a 24-month horizon on every model the admin saves them to.
    def test_trials_and_horizon_have_an_upper_limit(self):
        from django.core.exceptions import ValidationError

        from corporate_risk.models import MonteCarloKorporatConfig, MultiMetricMonteCarloResult

        cases = [
            (MultiMetricMonteCarloResult, "n_simulations", 100_000, 100_001),
            (MultiMetricMonteCarloResult, "forecast_periods", 24, 25),
            (MonteCarloKorporatConfig, "n_simulations", 100_000, 100_001),
        ]
        for model, name, allowed, too_big in cases:
            field = model._meta.get_field(name)
            with self.subTest(model=model.__name__, field=name):
                field.run_validators(allowed)
                with self.assertRaises(ValidationError):
                    field.run_validators(too_big)
