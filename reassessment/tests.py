from types import SimpleNamespace
from unittest.mock import patch

from django.contrib import admin
from django.test import SimpleTestCase

from reassessment.admin import ReAssessmentAdmin
from reassessment.models import ReAssessment


class WorkflowButtonsTests(SimpleTestCase):
    # reverse is patched: this admin is registered on admin.site, which is not routed.
    @patch("reassessment.admin.reverse", side_effect=lambda name, args: f"/x/{args[0]}/")
    def test_workflow_buttons_returns_html_for_status_with_buttons(self, _reverse):
        model_admin = ReAssessmentAdmin(ReAssessment, admin.site)
        obj = SimpleNamespace(pk=5, status="submitted")

        html = model_admin.workflow_buttons(obj)

        self.assertIn("Approve RKM", html)
        self.assertIn('href="/x/5/"', html)
