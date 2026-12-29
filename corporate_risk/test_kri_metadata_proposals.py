from django.test import SimpleTestCase
from .kri_metadata_proposals import propose


class MetadataProposalTests(SimpleTestCase):

    def test_percentage(self):
        p = propose("EAF", "≥ 85%", "80–85%", "< 80%")
        self.assertEqual(p["target_unit"]["value"], "%")

    def test_month(self):
        p = propose("Cash coverage", "≥ 3 bulan", "1–3 bulan", "< 1 bulan")
        self.assertEqual(p["target_unit"]["value"], "bulan")

    def test_day(self):
        p = propose("Stok", "≥ 20 hari", "10–19 hari", "< 10 hari")
        self.assertEqual(p["target_unit"]["value"], "hari")

    def test_mixed_units(self):
        p = propose("Cadangan daya", "> 60 MW", "50%", "< 30 MW")
        self.assertNotIn("target_unit", p)

    def test_ratio(self):
        p = propose(
            "Realisasi penjualan terhadap target RKAP",
            "≥ 100%", "95–99%", "< 95%"
        )
        self.assertIn("measurement_method", p)

    def test_leading_candidate(self):
        p = propose(
            "Proyeksi reserve margin",
            "≥ 30%", "20–30%", "< 20%"
        )
        self.assertEqual(p["classification"]["value"], "Leading")
