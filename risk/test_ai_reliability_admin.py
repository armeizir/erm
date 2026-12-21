from unittest.mock import Mock, patch
from types import SimpleNamespace
from django.test import SimpleTestCase, RequestFactory
from django.core.exceptions import PermissionDenied
from risk.ai_reliability_admin import AIReliabilityMixin

class DiagnosticTests(SimpleTestCase):
    def setUp(self):
        self.admin=Mock();self.factory=RequestFactory()
        self.admin.get_object.return_value=SimpleNamespace(pk=1,ai_aktif=True,ai_provider="gemini",ai_model="model",ai_api_key="CIPHERTEXT")
        self.admin.admin_site.name="risk_admin"
        self.admin.admin_site.each_context.return_value={}
        self.admin.model._meta=Mock()
    def req(self,method="get",superuser=True):
        r=getattr(self.factory,method)("/",data={"action":"test"} if method=="post" else {})
        r.user=SimpleNamespace(is_active=True,is_staff=True,is_superuser=superuser)
        return r
    def test_non_superuser_denied(self):
        with self.assertRaises(PermissionDenied):AIReliabilityMixin.gemini_diagnostics(self.admin,self.req("post",False),1)
    def test_no_external_get(self):
        with patch("risk.ai_reliability_admin.service.probe") as f,patch("risk.ai_reliability_admin.service.list_models") as m:
            response=AIReliabilityMixin.gemini_diagnostics(self.admin,self.req(),1)
            self.assertEqual(response.status_code,200);f.assert_not_called();m.assert_not_called()
            self.assertNotIn("CIPHERTEXT",str(response.context_data))
    def test_post_calls_probe(self):
        with patch("risk.ai_reliability_admin.service.probe",return_value=0.1) as f:
            response=AIReliabilityMixin.gemini_diagnostics(self.admin,self.req("post"),1)
            f.assert_called_once();self.assertEqual(response.context_data["result"],0.1)
    def test_change_permission(self):
        self.admin.has_change_permission.return_value=False
        with self.assertRaises(PermissionDenied):AIReliabilityMixin.gemini_diagnostics(self.admin,self.req("post"),1)
