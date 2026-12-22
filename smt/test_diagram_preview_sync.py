from io import BytesIO
from urllib.parse import quote
import base64
import unittest
import zlib
from PIL import Image, PngImagePlugin
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from .diagram_preview_sync import STAMP, checked_png, master_hash, graph_signature
from .diagram_output import normalize_png

XML = '<mxGraphModel dx="100"><root><mxCell id="0"/><mxCell id="1" parent="0"/><mxCell id="2" edge="1" parent="1" value="Ya" style="html=1;"><mxGeometry relative="1" as="geometry"/></mxCell></root></mxGraphModel>'
OTHER = XML.replace('value="Ya"', 'value="Tidak"')

def uploaded(xml=None):
    bio = BytesIO()
    info = PngImagePlugin.PngInfo()
    if xml is not None:
        info.add_text('mxfile', quote(xml, safe=''))
    Image.new('RGB', (40, 50), 'white').save(bio, 'PNG', pnginfo=info)
    return SimpleUploadedFile('preview.png', bio.getvalue())


class PreviewSyncTests(unittest.TestCase):
    def test_editable_png_matches(self):
        result = normalize_png(uploaded(XML), XML, require_embedded=True)
        with Image.open(BytesIO(result)) as im:
            self.assertEqual(im.info[STAMP], master_hash(XML))
            self.assertNotIn('mxfile', im.info)
        self.assertEqual(checked_png(result, XML), result)

    def test_mismatched_edge_label_rejected(self):
        with self.assertRaises(ValidationError):
            normalize_png(uploaded(OTHER), XML, require_embedded=True)

    def test_missing_master_rejected_for_editor(self):
        with self.assertRaises(ValidationError):
            normalize_png(uploaded(), XML, require_embedded=True)

    def test_legacy_png_still_works_unverified(self):
        result = normalize_png(uploaded(), XML)
        self.assertEqual(checked_png(result, XML), result)
        with Image.open(BytesIO(result)) as im:
            self.assertNotIn(STAMP, im.info)

    def test_checked_preview_mismatch_blocks_export(self):
        result = normalize_png(uploaded(XML), XML, require_embedded=True)
        with self.assertRaises(ValidationError):
            checked_png(result, OTHER)

    def test_compressed_wrapper_and_viewport_metadata(self):
        comp = zlib.compressobj(wbits=-15)
        body = comp.compress(quote(XML.replace('dx="100"', 'dx="200"'), safe='').encode()) + comp.flush()
        wrapped = '<mxfile><diagram id="p">' + base64.b64encode(body).decode() + '</diagram></mxfile>'
        self.assertEqual(graph_signature(wrapped), graph_signature(XML))
        normalize_png(uploaded(wrapped), XML, require_embedded=True)

    def test_style_and_geometry_not_ignored(self):
        for changed in [XML.replace('html=1;', 'html=0;'), XML.replace('relative="1"', 'relative="0"')]:
            with self.assertRaises(ValidationError):
                normalize_png(uploaded(changed), XML, require_embedded=True)
