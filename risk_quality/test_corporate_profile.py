from types import SimpleNamespace as NS
from unittest.mock import patch, Mock
from django.test import SimpleTestCase
from .corporate_profile import missing, interval, overlaps, threshold_review, assess_item, profile_panel


def item(**kw):
    base=dict(peristiwa_risiko='Risiko',sasaran_korporat='Sasaran',sasaran_kbumn_id=1,kategori_risiko_id=1,taksonomi_t3_id=1,deskripsi_peristiwa_risiko='Uraian',rkap_item_id=1,dampak=2,kemungkinan=3,level_risiko=10,residual_dampak=2,residual_kemungkinan=3,residual_level_risiko=10)
    cell=NS(skor=10,skala_dampak=NS(urutan=2),skala_probabilitas=NS(urutan=3))
    base.update(matrix_cell_inheren=cell,matrix_cell_residual=cell)
    base.update(kw)
    return NS(**base)


def cause(**kw):
    base=dict(urutan=1,penyebab_risiko='C',pemilik_risiko_id=1,kode_penyebab_risiko='K',existing_control='X',key_risk_indicators='KRI',jenis_existing_control_id=1,penilaian_efektivitas_kontrol_id=1,kategori_dampak_id=1,deskripsi_dampak='D',perkiraan_waktu_terpapar='T',unit_satuan_kri='%',threshold_aman='>=90%',threshold_hati_hati='<90%',threshold_bahaya='<75%')
    base.update(kw)
    return NS(**base)


class CorporateProfileTests(SimpleTestCase):
    def test_placeholder_and_zero(self):
        self.assertTrue(missing('[DRAFT] Sasaran belum ditetapkan'))
        self.assertTrue(missing('<p>&nbsp;</p>'))
        self.assertFalse(missing(0))
        self.assertFalse(missing('0'))
    def test_overlap(self):
        self.assertTrue(overlaps(interval('<90%'),interval('<75%')))
        self.assertFalse(overlaps(interval('<90%'),interval('>=90%')))
        self.assertIn('tumpang tindih',threshold_review(['>=90%','<90%','<75%']))
    def test_ambiguous_text_never_safe(self):
        self.assertIn('manual',threshold_review(['H-3','H','H+3']))
        self.assertIsNone(threshold_review(['','H','H+3']))
    def test_dynamic_objective(self):
        self.assertTrue(any(f['field']=='Sasaran korporat' for f in assess_item(item(sasaran_korporat='[DRAFT] x'))))
        self.assertFalse(any(f['field']=='Sasaran korporat' for f in assess_item(item())))
    def test_duplicate_and_missing_owner(self):
        fs=assess_item(item(),[cause(pemilik_risiko_id=None),cause(urutan=2)])
        self.assertEqual(sum(f['field']=='Kode penyebab' for f in fs),2)
        self.assertEqual(sum(f['field']=='Risk Owner' for f in fs),1)
    def test_hidden_children_not_flagged(self):
        self.assertFalse(assess_item(item(),None,None,None))
        self.assertTrue(assess_item(item(),[],[],[]))
    def test_matrix_uses_stored_cell_not_product(self):
        self.assertFalse(assess_item(item()))
        self.assertTrue(any(f['field']=='Inheren' for f in assess_item(item(level_risiko=6))))
    def test_no_post_or_unsaved(self):
        self.assertIsNone(profile_panel(Mock(),NS(method='POST'),NS(pk=1)))
        self.assertIsNone(profile_panel(Mock(),NS(method='GET'),NS(pk=None)))
    def test_template_escapes_risk_title(self):
        from django.template.loader import render_to_string
        html=render_to_string('admin/risk_quality/profile_panel.html',{'rpqr_panel':dict(count=1,missing=0,review=0,rows=[dict(number=1,title='<script>bad</script>',missing=0,review=0,findings=[])])})
        self.assertNotIn('<script>bad</script>',html)
        self.assertIn('&lt;script&gt;',html)
