from types import SimpleNamespace
from django.test import SimpleTestCase
from django.template.loader import render_to_string
from .profile_visuals import coordinate,map_rows,shift_rows,distribution_rows,definition

def risk(no,k,d,rk,rd,level='High',residual='Moderate'):
    return SimpleNamespace(no_risiko=no,peristiwa_risiko='Uji',kemungkinan=k,dampak=d,
        residual_kemungkinan=rk,residual_dampak=rd,level_risiko=level,residual_level_risiko=residual)

class ProfileVisualTests(SimpleTestCase):
    def setUp(self):
        self.risks=[risk(1,5,3,3,2),risk(2,5,3,0,2),risk(3,None,6,2,1)]
    def test_coordinates(self):
        self.assertEqual(coordinate('3.0'),3)
        for x in (True,0,6,2.5,'High',None,'NaN','Infinity'):
            self.assertIsNone(coordinate(x))
    def test_map(self):
        rows=map_rows(self.risks)
        self.assertEqual(rows[1][3],'R1, R2')
        self.assertEqual(rows[6][1],'R3')
        self.assertEqual(rows[7][1],'2')
        self.assertEqual(rows[8][1],'3')
        self.assertEqual(map_rows(self.risks,True)[6][1],'R2')
    def test_shift(self):
        rows=shift_rows(self.risks)
        self.assertEqual(rows[1][-1],'ΔK -2; ΔD -1')
        self.assertEqual(rows[2][-1],'Tidak dapat dibandingkan')
    def test_distribution(self):
        rows=distribution_rows(self.risks)
        self.assertIn(['High','3','0','3'],rows)
        self.assertIn(['Moderate','0','3','3'],rows)
    def test_templates(self):
        html=render_to_string('admin/risk_book/source_visual.html',{'source_key':'inherent_map','source_rows':map_rows(self.risks)})
        self.assertIn('R1, R2',html)
        self.assertIn('bukan tingkat risiko resmi',html)
        html=render_to_string('admin/risk_book/source_visual.html',{'source_key':'distribution','source_rows':distribution_rows(self.risks)})
        self.assertIn('width:100%',html)
        self.assertIn('High',html)
    def test_draft_definition(self):
        self.assertIn('Take Out',definition('kri_detail'))
