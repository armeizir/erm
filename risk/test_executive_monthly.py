from types import SimpleNamespace as NS
from unittest.mock import Mock
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from risk.executive_monthly_admin import snapshot, validate_ready


class MonthlyBriefTests(SimpleTestCase):
    def brief(self, progress=0):
        row=Mock(name='mitigation')
        row.name='Evaluasi kontrak pasokan';row.pic='PIC';row.progress=progress
        row.deadline=NS(isoformat=lambda:'2026-09-30');row.obstacle=''
        brief=Mock()
        brief.drivers=' Penyebab satu \n\nPenyebab dua '
        brief.concerns='Keputusan kontrak'
        brief.mitigations.all.return_value=[row]
        brief.mitigations.order_by.return_value=[row]
        return brief,row

    def test_snapshot_normalizes_lines(self):
        brief,_=self.brief()
        self.assertEqual(snapshot(brief)['drivers'],['Penyebab satu','Penyebab dua'])

    def test_zero_progress_is_valid(self):
        brief,_=self.brief()
        validate_ready(brief)
        self.assertEqual(snapshot(brief)['programs'][0]['status'],'0%')

    def test_missing_progress_blocks_submit(self):
        brief,_=self.brief(None)
        with self.assertRaises(ValidationError): validate_ready(brief)

    def test_missing_deadline_blocks_submit(self):
        brief,row=self.brief();row.deadline=None
        with self.assertRaises(ValidationError): validate_ready(brief)

    def test_empty_concerns_blocks_submit(self):
        brief,_=self.brief();brief.concerns=' '
        with self.assertRaises(ValidationError): validate_ready(brief)

    def test_more_than_four_programs_blocked(self):
        brief,row=self.brief();brief.mitigations.all.return_value=[row]*5
        with self.assertRaises(ValidationError): validate_ready(brief)

    def test_snapshot_detached_from_draft_changes(self):
        brief,row=self.brief();published=snapshot(brief)
        row.name='New draft';brief.drivers='Changed'
        self.assertEqual(published['programs'][0]['name'],'Evaluasi kontrak pasokan')
        self.assertEqual(published['drivers'][0],'Penyebab satu')

    def test_complete_progress_class(self):
        brief,_=self.brief(100)
        self.assertEqual(snapshot(brief)['programs'][0]['class'],'on-track')
