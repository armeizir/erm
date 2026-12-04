from django.test import TestCase
from django.core.exceptions import ValidationError
from icofr.models import RCMSet,RCMType,RCMImportBatch,ICoFRStage
from icofr.forms import RCMUploadForm
from icofr.services.importer import detect_metadata
from icofr.services.exporter import _headers
from openpyxl import Workbook
class AlignmentTests(TestCase):
 def test_nonfinancial_only_valid(self):
  r=RCMSet(rcm_type='TLC',version='NFR',scope_icofr=False,scope_nonfinancial=True);r.full_clean();r.save();self.assertEqual(r.scope_display,'Pelaporan Nonkeuangan')
 def test_legacy_not_reclassified(self):
  r=RCMSet.objects.create(rcm_type='TLC',version='legacy');self.assertTrue(r.scope_icofr);self.assertFalse(r.scope_nonfinancial)
 def test_no_scope_invalid(self):
  r=RCMSet(rcm_type='TLC',version='empty',scope_icofr=False);self.assertRaises(ValidationError,r.full_clean)
 def test_it_layers(self):
  for kind in ['ITELC','ITAC']:
   r=RCMSet(rcm_type=kind,version=kind);r.full_clean();r.save()
   self.assertIn('control_area',[x[0] for x in _headers(kind)])
 def test_it_entity_detected_before_entity(self):
  w=Workbook();w.active.append(['Jenis','IT Entity Level Control (ITELC)']);w.active.append(['Versi','test']);self.assertEqual(detect_metadata(w.active)[0],'ITELC')
 def test_line_labels(self):
  self.assertIn('Internal Control Testing',ICoFRStage.LINE2.label);self.assertIn('TOD dan TOE',ICoFRStage.LINE3.label)
