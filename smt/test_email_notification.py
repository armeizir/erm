from types import SimpleNamespace
from django.test import SimpleTestCase
from .email_notification import notification, html_body, STAGES

class NotificationTests(SimpleTestCase):
    def test_all_stages_and_escaping(self):
        doc = SimpleNamespace(nomor='PI-TEST', revisi='06', judul='<script>Judul</script>' + 'X'*255, get_jenis_display=lambda: 'Prosedur Integrasi (PI)')
        person = dict(name='Nama Uji', role='penyusun', position='Manager')
        round = SimpleNamespace(document=doc, roster=[person], url='https://erm.plnbatam.com/admin/smt/test/')
        for stage in STAGES:
            with self.subTest(stage=stage):
                subject, body = notification(round, stage, person, '<b>Catatan</b>' if stage == 'returned' else '')
                self.assertLessEqual(len(subject), 200)
                self.assertIn(doc.judul, body)
                self.assertIn('Nama Uji', body)
                html = html_body(body, stage, round.url)
                self.assertNotIn('<script>', html)
                self.assertIn('&lt;script&gt;', html)
                self.assertIn('href="https://erm.plnbatam.com/', html)
                self.assertNotIn('href=', html_body(body, stage, 'javascript:alert(1)'))
                if stage == 'returned':
                    self.assertIn('&lt;b&gt;Catatan&lt;/b&gt;', html)
