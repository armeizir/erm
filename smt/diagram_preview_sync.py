"""Validate Draw.io editable PNG against the master; never execute diagram markup."""
import base64
import hashlib
import zlib
from io import BytesIO
from urllib.parse import unquote
import xml.etree.ElementTree as ET
from django.core.exceptions import ValidationError
from PIL import Image
from .diagram_service import MAX_XML, parse_xml, validate_xml

STAMP = 'prisma_master_sha256'


def master_hash(xml):
    return hashlib.sha256(xml.encode('utf-8')).hexdigest()


def graph_signature(xml):
    validate_xml(xml)
    root = parse_xml(xml)
    if root.tag == 'mxfile':
        if len(root) != 1:
            raise ValidationError('Preview hanya mendukung satu halaman.')
        page = root[0]
        if len(page):
            root = page[0]
        else:
            dec = zlib.decompressobj(-15)
            raw = dec.decompress(base64.b64decode(page.text.strip(), validate=True), MAX_XML + 1)
            if len(raw) > MAX_XML or not dec.eof or dec.unused_data:
                raise ValidationError('Master PNG terkompresi tidak valid.')
            root = parse_xml(unquote(raw.decode('utf-8')))
    # Ignore wrapper and viewport metadata, not any cell labels, styles,
    # geometry, layer visibility, ordering or edge connections.
    cells = root.find('root')
    if cells is None:
        raise ValidationError('Master diagram tidak valid.')
    for node in cells.iter():
        if len(node) and node.text and not node.text.strip():
            node.text = None
        if node.tail and not node.tail.strip():
            node.tail = None
    return ET.canonicalize(ET.tostring(cells, encoding='unicode'))


def validate_embedded_master(image, xml, required=False):
    value = image.info.get('mxfile') or image.info.get('mxGraphModel')
    if not value:
        if required:
            raise ValidationError('PNG tidak menyertakan master Draw.io. Coba Regenerate Preview di editor internal.')
        return False
    if not isinstance(value, str) or len(value) > MAX_XML * 6:
        raise ValidationError('Master tertanam tidak valid atau terlalu besar.')
    try:
        embedded = value.strip() if value.lstrip().startswith('<') else unquote(value).strip()
        if graph_signature(embedded) != graph_signature(xml):
            raise ValidationError('Master dan preview PNG berbeda. Tidak ada perubahan disimpan; buka editor dan coba kembali.')
    except (ValueError, UnicodeError, zlib.error, ET.ParseError) as exc:
        raise ValidationError('Master tertanam pada PNG tidak valid.') from exc
    return True


def checked_png(raw, xml):
    """For checked PNGs, reject a later mismatch. Legacy PNG remains readable."""
    with Image.open(BytesIO(raw)) as image:
        recorded = image.info.get(STAMP)
        if recorded is not None and recorded != master_hash(xml):
            raise ValidationError('Preview PNG tidak cocok dengan master. Regenerate Preview sebelum ekspor.')
    return raw
