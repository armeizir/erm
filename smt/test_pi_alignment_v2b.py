from unittest.mock import patch, Mock
from django.test import SimpleTestCase, RequestFactory
from django.core.exceptions import PermissionDenied
from .pi_alignment_v2b import corporate_allowed, corporate_view, clean_view
from .pi_editorial_core import clean_editorial

class AccessTests(SimpleTestCase):
    def test_requires_mrk_or_superuser(self):
        u=Mock(is_superuser=False);u.has_perm.return_value=True
        with patch("corporate_risk.kri_workflow.staff",return_value=True),patch("corporate_risk.kri_workflow.mrk",return_value=False):
            self.assertFalse(corporate_allowed(u))
            u.is_superuser=True
            self.assertTrue(corporate_allowed(u))
            u.has_perm.return_value=False
            self.assertFalse(corporate_allowed(u))
    def test_corporate_denied_before_query(self):
        req=RequestFactory().get("/");req.user=Mock()
        with patch("smt.ordered_annex_admin._document",return_value=Mock()),patch("smt.pi_alignment_v2b.corporate_allowed",return_value=False):
            with self.assertRaises(PermissionDenied):corporate_view(Mock(),req,1)
    def test_cleanup_requires_document_change(self):
        req=RequestFactory().post("/");req.user=Mock()
        with patch("smt.ordered_annex_admin._document",side_effect=PermissionDenied) as guard:
            with self.assertRaises(PermissionDenied):clean_view(Mock(),req,1)
            self.assertTrue(guard.call_args.args[-1])
    def test_no_post_monitoring(self):
        self.assertEqual(corporate_view(Mock(),RequestFactory().post("/"),1).status_code,405)
    def test_no_substring_cleanup(self):
        note="Diadaptasi dari halaman 8 PDF sumber Rev. 05; disajikan kembali untuk melengkapi draf Rev. 06. Petunjuk pengisian."
        data={"catalog":[7],"native_note":note,"items":[],"extra_items":[]}
        self.assertEqual(clean_editorial(data),(data,[]))
