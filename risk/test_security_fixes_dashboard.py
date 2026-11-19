import re

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.utils import timezone
from django.test import TestCase
from django.urls import reverse

from risk.models import KontrakManajemen


class DashboardScriptEscapingTests(TestCase):
    def test_dashboard_script_escapes_dynamic_fields(self):
        root = get_user_model().objects.create_superuser("root", "r@example.invalid", "x")
        KontrakManajemen.objects.create(
            judul="KM", tahun=timezone.localdate().year,
            unit_bisnis=Group.objects.create(name="BID TEST"),
        )
        self.client.force_login(root)
        html = self.client.get(reverse("dashboard")).content.decode()
        blocks = html.split("<script>")
        cell = next(b for b in blocks if "function renderCell" in b)
        v3 = next(b for b in blocks if "BOD_EXECUTIVE_DASHBOARD_V3_JS" in b)
        for block in (cell, v3):
            self.assertEqual(len(re.findall(r"const\s+esc\s*=", block)), 1)

        # renderCell: every interpolation of record data goes through esc(
        interpolations = re.findall(r"\$\{([^}]*)\}", cell.split("detailBody.innerHTML = risks.map")[1].split("document.querySelectorAll('.filters")[0])
        data_refs = [i for i in interpolations if "risk." in i or i.strip() in ("impact", "likelihood")]
        self.assertTrue(data_refs)
        for ref in data_refs:
            self.assertTrue(ref.strip().startswith(("esc(", "safeColor(")), ref)
        self.assertIn(r"/^#[0-9a-fA-F]{3,8}$/", cell)

        # drill-down: no raw field concatenated into markup
        self.assertIsNone(re.search(r"(td>|atitle\">|atext\">)['\"]\s*\+\s*\(?(r\.|a\[)", v3))
        for field in ("r.event", "r.owner", "r.score", "r.level", "r.status", "a[1]", "a[2]"):
            self.assertIn("esc(" + field, v3)
