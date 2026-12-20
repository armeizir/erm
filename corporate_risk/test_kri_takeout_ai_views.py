from types import SimpleNamespace as NS
from unittest.mock import patch, Mock
from contextlib import ExitStack
from django.test import SimpleTestCase, RequestFactory
from django.core.exceptions import PermissionDenied
from . import kri_takeout_views as view
from .test_kri_takeout_ai_review import row

class TakeoutAIViewTests(SimpleTestCase):
    def setUp(self):
        self.r=row()
        self.r.pk=1
        self.r.takeout_events=Mock()
        self.req=RequestFactory()
        self.admin=Mock()
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        def stub(name,**kw):
            return self.stack.enter_context(patch("corporate_risk.kri_takeout_views."+name,**kw))
        self.scope=stub("scope")
        self.scope.return_value.filter.return_value.first.return_value=self.r
        stub("get_object_or_404",return_value=self.r)
        stub("st.proposed",return_value=True)
        stub("st.group_rows",return_value=[self.r])
        stub("st.event",return_value=None)
        stub("st.unresolved",return_value=True)
        self.token=stub("svc.token",return_value="v1")
        stub("svc.actions",return_value=[])
        self.decide=stub("svc.decide")
        stub("kqr.route",return_value="/review/")
        stub("context",side_effect=lambda *a,**kw:kw)
        stub("render",side_effect=lambda req,tpl,c:c)
        self.provider=stub("ai.generate",return_value={"kandidat":[]})
        self.redirect=stub("redirect",return_value="redirect")
        stub("messages.error")
        self.config=self.stack.enter_context(patch("risk.models.AppSetting.objects"))
    def call(self,post=None,superuser=True):
        req=self.req.get("/") if post is None else self.req.post("/",post)
        req.user=NS(is_active=True,is_superuser=superuser)
        return view.detail(self.admin,req,1)
    def test_get_no_external_call(self):
        self.assertEqual(self.call()["local_advice"]["recommendation"],"Minta Klarifikasi BPO")
        self.provider.assert_not_called()
        self.decide.assert_not_called()
    def test_consent_and_role(self):
        t=self.call()["ai_token"]
        with self.assertRaises(PermissionDenied):self.call({"action":"ai_review","ai_token":t,"consent":"yes"},False)
        self.assertTrue(self.call({"action":"ai_review","ai_token":t})["ai_error"])
        self.assertTrue(self.call({"action":"ai_review","ai_token":"old","consent":"yes"})["ai_error"])
        self.provider.assert_not_called()
        self.decide.assert_not_called()
    def test_valid_and_stale_result(self):
        t=self.call()["ai_token"]
        post={"action":"ai_review","ai_token":t,"consent":"yes"}
        self.assertIsNotNone(self.call(post)["ai_result"])
        self.token.side_effect=["v1","v2"]
        self.assertEqual(self.call(post),"redirect")
        self.decide.assert_not_called()
