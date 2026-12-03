import re
import xml.etree.ElementTree as ET
import base64, binascii, zlib
from django.core.exceptions import ValidationError

MAX_XML = 1_000_000
EMPTY_XML = '<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/></root></mxGraphModel>'

def parse_xml(raw):
    if not isinstance(raw, str) or not raw.strip() or len(raw.encode('utf-8')) > MAX_XML:
        raise ValidationError('XML kosong atau melebihi 1 MB.')
    if re.search(r'<!\s*(DOCTYPE|ENTITY)', raw, re.I):
        raise ValidationError('DTD/entity tidak diizinkan.')
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValidationError('XML Draw.io tidak valid.') from exc

def validate_xml(raw):
    root = parse_xml(raw)
    if root.tag == 'mxGraphModel':
        graphs = [root]
    elif root.tag == 'mxfile':
        graphs = []
        for page in root:
            if page.tag != 'diagram':
                raise ValidationError('Struktur halaman tidak valid.')
            if len(page) == 1 and page[0].tag == 'mxGraphModel':
                graphs.append(page[0])
            elif len(page) == 0 and page.text:
                try:
                    from urllib.parse import unquote
                    dec = zlib.decompressobj(-15)
                    value = dec.decompress(base64.b64decode(page.text.strip(), validate=True), MAX_XML + 1)
                    if len(value) > MAX_XML or not dec.eof or dec.unused_data:
                        raise ValueError('compressed size')
                    graphs.append(parse_xml(unquote(value.decode('utf-8'))))
                except (ValueError, binascii.Error, zlib.error, UnicodeError) as exc:
                    raise ValidationError('Halaman terkompresi tidak valid.') from exc
            else:
                raise ValidationError('Halaman diagram tidak valid.')
        if not 1 <= len(graphs) <= 20:
            raise ValidationError('Diagram harus memiliki 1–20 halaman.')
    else:
        raise ValidationError('Gunakan file mxfile atau mxGraphModel Draw.io.')
    for graph in graphs:
        if graph.tag != 'mxGraphModel' or graph.find('root') is None or sum(1 for _ in graph.iter()) > 15000:
            raise ValidationError('Struktur graph tidak valid atau terlalu besar.')
    return raw
