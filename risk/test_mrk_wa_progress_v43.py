from unittest.mock import patch
from django.test import SimpleTestCase, TransactionTestCase
from risk.mrk_wa_history import compare, target_key
from risk.mrk_wa_models import MRKWhatsAppAudit
from risk import mrk_wa_center as center


class ProgressComparisonTests(SimpleTestCase):
    def test_first_baseline(self):
        self.assertIn("baseline",compare(None,{}))

    def test_kri_improvement(self):
        a={"kind":"kri","version":1,
           "records":{"1":{"unit":"block","method":"pass"}}}
        b={"kind":"kri","version":1,
           "records":{"1":{"unit":"pass","method":"pass"}}}
        text=compare(a,b)
        self.assertIn("+50.00",text)
        self.assertIn("terdeteksi 1; baru 0",text)

    def test_scope_changed(self):
        a={"kind":"kri","version":1,
           "records":{"1":{"unit":"block"}}}
        b={"kind":"kri","version":1,
           "records":{"1":{"unit":"pass"},"2":{"unit":"pass"}}}
        self.assertIn("cakupan berubah",compare(a,b))

    def test_profile_progress(self):
        a={"kind":"profile","version":1,
           "records":{"1":{"missing":["Kategori risiko"]}}}
        b={"kind":"profile","version":1,
           "records":{"1":{"missing":[]}}}
        self.assertIn("+100.00",compare(a,b))


class HistoryDeliveryTests(TransactionTestCase):
    def test_official_only(self):
        recipient="6281234567890"
        snapshot={"kind":"kri","version":1,
                  "records":{"1":{"unit":"pass"}}}

        message={
            "section":"kri",
            "profile":1,
            "body":"mock",
            "length":4,
            "snapshot":snapshot,
            "target_hash":target_key(recipient),
        }

        with patch.object(center.v2,"dispatch",
                          return_value="ACCEPTED: mocked"):
            center.send_messages([message],recipient,"test")
            center.send_messages([message],recipient,"official")

        test=MRKWhatsAppAudit.objects.get(mode="test")
        official=MRKWhatsAppAudit.objects.get(mode="official")

        self.assertEqual(test.progress_snapshot,{})
        self.assertEqual(official.progress_snapshot,snapshot)

    def test_skipped_not_recorded(self):
        recipient="6281234567890"
        message={
            "section":"kri",
            "profile":1,
            "body":"mock",
            "length":4,
            "snapshot":{"kind":"kri","version":1,"records":{}},
            "target_hash":target_key(recipient),
        }

        with patch.object(center.v2,"dispatch",
                          return_value="SKIP: mocked"):
            center.send_messages([message],recipient,"official")

        audit=MRKWhatsAppAudit.objects.get()
        self.assertEqual(audit.status,"SKIPPED")
        self.assertEqual(audit.progress_snapshot,{})
