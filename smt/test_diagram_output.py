from io import BytesIO
from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from .test_process_designer import ProcessDesignerTests
from .diagram_service import EMPTY_XML
from .diagram_output import normalize_png
from .pdf import build_document_pdf

class DiagramOutputTests(ProcessDesignerTests):
    def test_png_preview_and_pdf(self):
        stream = BytesIO(); Image.new('RGB',(800,400),'white').save(stream,'PNG')
        result = self.save(preview_png=SimpleUploadedFile('preview.png',stream.getvalue()),orientation='landscape')
        self.assertEqual(result.status_code,200)
        item = self.doc.process_diagrams.first()
        self.assertTrue(item.preview_png)
        self.assertEqual(self.client.get(self.url()+'?preview=1')['Content-Type'],'image/png')
        self.assertTrue(build_document_pdf(self.doc).startswith(b'%PDF-'))
        self.assertEqual(self.save(1,orientation='portrait',placement='prosedur').status_code,200)
        self.assertTrue(build_document_pdf(self.doc).startswith(b'%PDF-'))
        self.assertEqual(self.doc.process_diagrams.count(),2)
        self.assertTrue(self.doc.process_diagrams.first().preview_png)
        self.assertEqual(self.save(2,xml=EMPTY_XML.replace('<root>','<root><mxCell id="x"/>')).status_code,200)
        self.assertIsNone(self.doc.process_diagrams.first().preview_png)
    def test_invalid_png(self):
        self.assertEqual(self.save(preview_png=SimpleUploadedFile('bad.png',b'not png')).status_code,400)
        self.assertFalse(self.doc.process_diagrams.exists())
