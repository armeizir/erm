from types import SimpleNamespace as NS
from unittest import TestCase, mock
import json
from . import kri_takeout_advice as advice, kri_takeout_ai as ai
from .kri_ai_review import ReviewError

def row(title="Penambahan proteksi petir transmisi",note=""):
    return NS(indicator=title,category="Transmisi",code="TEST",source_notes={"notes":note},
              risk=NS(peristiwa_risiko="Keandalan"),frequency="Bulanan",green="",yellow="",red="",
              pic="PRIVATE_PIC",evidence="PRIVATE_EVIDENCE",review_notes="PRIVATE_NOTES")

def answer(**kw):
    return json.dumps(dict(klasifikasi="Risk treatment",relevansi="Berpotensi relevan",
        rekomendasi=ai.CHOICES[2],kandidat=[],**{k:"Perlu verifikasi" for k in ai.FIELDS})|kw)

class TakeoutAdviceTests(TestCase):
    def test_lightning_and_missing_reason(self):
        r=row()
        a=advice.analyze(r,[])
        self.assertEqual(a["recommendation"],"Minta Klarifikasi BPO")
        self.assertIn("aktivitas",a["classification"])
        self.assertIn("rawan petir",a["leading"])
        self.assertIn("kejadian",a["lagging"])
    def test_similarity_and_data_minimization(self):
        r=row(note="PRIVATE_BPO");c=row("Gangguan petir transmisi")
        self.assertEqual(len(advice.analyze(r,[c])["matches"]),1)
        p=ai.facts(r,[c])
        self.assertNotIn("PRIVATE",json.dumps(p))
        self.assertEqual(p["kandidat"][0]["alias"],"C1")
    def test_no_reason_cannot_recommend_takeout(self):
        self.assertEqual(ai.validate(answer(),ai.facts(row(),[]))["rekomendasi"],ai.CHOICES[0])
    def test_invalid_alias_and_enums(self):
        p=ai.facts(row(),[])
        for raw in (answer(kandidat=["C7"]),answer(rekomendasi="approved"),"not JSON",answer(kandidat=[{}])):
            with self.assertRaises(ReviewError):ai.validate(raw,p)
    def test_mocked_provider(self):
        cfg=NS(ai_aktif=True,ai_provider="gemini",ai_api_key="fake",ai_base_url="",ai_model="gemini-test")
        transport=mock.Mock(return_value=answer())
        ai.generate(cfg,ai.facts(row(),[]),transport)
        transport.assert_called_once()
        cfg.ai_base_url="https://example.com"
        with self.assertRaises(ReviewError):ai.generate(cfg,ai.facts(row(),[]),transport)
    def test_latest_bpo_reason(self):
        self.assertEqual(advice.reason_text(row(),NS(action="resubmitted",reason="Ada pengganti")),"Ada pengganti")
        self.assertEqual(advice.reason_text(row(),NS(action="clarification",reason="MRK bertanya")),"")
