from types import SimpleNamespace
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.test import SimpleTestCase, RequestFactory
from .pi_monitoring_admin import PiMonitoringMixin

class Harness(PiMonitoringMixin):
    def __init__(self, allowed=True, obj=None):
        self.allowed,self.obj=allowed,obj
    def has_view_permission(self,request,obj=None):
        return self.allowed
    def get_object(self,request,pk):
        return self.obj

class PiMonitoringAccessTests(SimpleTestCase):
    def setUp(self):
        self.factory=RequestFactory()
    def test_denied_model(self):
        with self.assertRaises(PermissionDenied):
            Harness(False,SimpleNamespace())._pi_report(self.factory.get("/"),1)
    def test_scoped_object_not_found(self):
        with self.assertRaises(Http404):
            Harness()._pi_report(self.factory.get("/"),2)
    def test_get_only(self):
        with self.assertRaises(PermissionDenied):
            Harness(True,SimpleNamespace())._pi_report(self.factory.post("/"),1)
    def test_draft_cannot_export(self):
        with self.assertRaises(PermissionDenied):
            Harness(True,SimpleNamespace(status="draft")).pi_monitoring_xlsx(self.factory.get("/"),1)
