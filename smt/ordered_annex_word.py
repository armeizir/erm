"""Bounded DOCX round trip for the text/table annexes, without Word execution."""
import copy
import hashlib
import json
import re
import zlib
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from django.core.exceptions import ValidationError
from lxml import etree

from .ordered_annex import export_docx, validate_data, get_item, kind, display_number

MAX_UPLOAD = 5_000_000
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
DC = '{http://purl.org/dc/elements/1.1/}'
PREFIX = 'prisma_anx_'
IDENTIFIER = 'PRISMA-ANNEX-WORD-1'


def item_hash(item):
    raw = json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()


def view_hash(data, number):
    return hashlib.sha256((item_hash(get_item(data, number))+'|'+str(display_number(data, number))).encode()).hexdigest()


def roles(item):
    for s, section in enumerate(item['sections']):
        yield f's{s}_title', 'p', section['title']
        yield f's{s}_note', 'p', section['note']
        for b, block in enumerate(section['blocks']):
            yield f's{s}_b{b}', 'p' if block['type'] == 'text' else 'tbl', block


def _marker(element, role, index):
    p = element if element.tag == W+'p' else element.find('.//'+W+'p')
    start = etree.Element(W+'bookmarkStart', {W+'id': str(index), W+'name': PREFIX+role})
    end = etree.Element(W+'bookmarkEnd', {W+'id': str(index)})
    p.insert(1 if len(p) and p[0].tag == W+'pPr' else 0, start)
    p.append(end)


def _text(element):
    result = []
    for node in element.iter():
        if node.tag == W+'t': result.append(node.text or '')
        elif node.tag in {W+'br', W+'cr'}: result.append('\n')
        elif node.tag == W+'tab': result.append('\t')
    return ''.join(result)


def _elements(body):
    for el in body:
        if el.tag == W+'sectPr': continue
        if el.tag not in {W+'p', W+'tbl'}:
            raise ValidationError('Struktur Word tidak didukung. Gunakan hasil Unduh Word PRISMA.')
        if el.tag == W+'p' and el.find('.//'+W+'sectPr') is not None and not _text(el): continue
        yield el


def export_word(data, number):
    """Keep native paragraphs/tables; bookmarks survive normal Word text edits."""
    if kind(data, number) != 'content': return export_docx(data, number)
    from docx import Document
    doc = Document(BytesIO(export_docx(data, number)))
    item = get_item(data, number)
    elements = iter(list(_elements(doc.element.body)))
    index = 7000
    for s, section in enumerate(item['sections']):
        heading = next(elements); _marker(heading, f's{s}_title', index); index += 1
        if section['note']:
            note = next(elements)
        else:
            note = etree.Element(W+'p'); heading.addnext(note)
        _marker(note, f's{s}_note', index); index += 1
        for b, block in enumerate(section['blocks']):
            _marker(next(elements), f's{s}_b{b}', index); index += 1
    doc.core_properties.identifier = f'{IDENTIFIER}|{number}|{view_hash(data, number)}'
    out = BytesIO(); doc.save(out)
    return out.getvalue()


def _xml(raw):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    root = etree.fromstring(raw, parser=parser)
    if root.getroottree().docinfo.doctype or any(isinstance(n, etree._Entity) for n in root.iter()):
        raise ValidationError('Word berisi deklarasi XML yang tidak didukung.')
    return root


def _read_package(raw):
    if not raw or len(raw) > MAX_UPLOAD:
        raise ValidationError('Gunakan file .docx maksimal 5 MB.')
    try:
        with ZipFile(BytesIO(raw)) as z:
            files = z.infolist(); names = [f.filename for f in files]
            if len(files) > 500 or len(names) != len(set(names)) or sum(f.file_size for f in files) > 25_000_000:
                raise ValidationError('Paket Word terlalu besar atau tidak valid.')
            if any(f.flag_bits & 1 or f.file_size > 10_000_000 or f.file_size > 500 * max(f.compress_size, 1) for f in files):
                raise ValidationError('Paket Word terenkripsi atau melebihi batas pembacaan.')
            if any(n.startswith('/') or '..' in n.split('/') or '\\' in n for n in names):
                raise ValidationError('Nama bagian paket Word tidak valid.')
            if any(n.lower().endswith(('vbaproject.bin', '.docm')) for n in names):
                raise ValidationError('Gunakan .docx tanpa macro.')
            types = _xml(z.read('[Content_Types].xml'))
            if any(any(key in value.lower() for key in ('macroenabled', 'vbaproject', 'oleobject')) for node in types for value in node.attrib.values()):
                raise ValidationError('Gunakan .docx tanpa macro atau objek tertanam.')
            if z.getinfo('word/document.xml').file_size > 5_000_000:
                raise ValidationError('Isi Word terlalu besar.')
            document = _xml(z.read('word/document.xml'))
            core = _xml(z.read('docProps/core.xml')) if 'docProps/core.xml' in names else None
            identifier = core.findtext(DC+'identifier', '') if core is not None else ''
    except ValidationError: raise
    except (BadZipFile, KeyError, ValueError, OSError, RuntimeError, NotImplementedError, EOFError, zlib.error, etree.XMLSyntaxError) as exc:
        raise ValidationError('File bukan Word .docx yang dapat dibaca. Simpan ulang sebagai .docx.') from exc
    forbidden = {'drawing','pict','object','altChunk','ins','del','moveFrom','moveTo','fldSimple','instrText','footnoteReference','endnoteReference','txbxContent','sdt','customXml','contentPart','subDoc','sym','numPr'}
    for node in document.iter():
        if not isinstance(node.tag, str): continue
        name = etree.QName(node)
        if name.localname in forbidden or name.namespace == 'http://schemas.openxmlformats.org/officeDocument/2006/math':
            raise ValidationError('Word berisi gambar, objek, field, atau perubahan terlacak. Gunakan tabel/teks dan selesaikan Track Changes sebelum mengunggah.')
    body = document.find(W+'body')
    if body is None: raise ValidationError('Isi Word tidak ditemukan.')
    return list(_elements(body)), identifier


def _table(element, block):
    if element.find('.//'+W+'tbl') is not None or element.find('.//'+W+'vMerge') is not None:
        raise ValidationError('Tabel bertingkat atau sel gabungan belum didukung; pertahankan kolom template PRISMA.')
    if any(n.get(W+'val') != '1' for n in element.iter(W+'gridSpan')) or any(True for _ in element.iter(W+'gridBefore')) or any(True for _ in element.iter(W+'gridAfter')):
        raise ValidationError('Sel/kolom gabungan tidak didukung. Pertahankan jumlah kolom template.')
    rows = []
    for row in element.findall(W+'tr'):
        cells = row.findall(W+'tc')
        if len(cells) != len(block['columns']):
            raise ValidationError(f'Jumlah kolom tabel harus tetap {len(block["columns"])}. Judul kolom dan isi baris dapat diubah.')
        rows.append(['\n'.join(_text(p) for p in cell.findall(W+'p')) for cell in cells])
    if not rows or len(rows)-1 > 30:
        raise ValidationError('Tabel harus mempunyai baris judul dan maksimal 30 baris isi.')
    if 'colors' in block and len(rows)-1 != len(block['colors']):
        raise ValidationError('Jumlah baris Peta Risiko tetap mengikuti matriks PRISMA.')
    result = copy.deepcopy(block); result['columns'] = rows[0]; result['rows'] = rows[1:]
    return result


def _bookmarked(elements, item):
    expected = [(r, kind) for r, kind, _ in roles(item)]
    found = []; values = {}; current = None
    for element in elements:
        markers = [n.get(W+'name')[len(PREFIX):] for n in element.iter(W+'bookmarkStart') if n.get(W+'name','').startswith(PREFIX)]
        if len(markers) > 1: raise ValidationError('Penanda Word tergandakan; unduh ulang template PRISMA.')
        if markers:
            current = markers[0]; kind = 'p' if element.tag == W+'p' else 'tbl'
            found.append((current, kind))
            if current in values: raise ValidationError('Penanda Word tergandakan; unduh ulang template PRISMA.')
            values[current] = [_text(element)] if kind == 'p' else element
        elif element.tag == W+'p' and not _text(element).strip():
            continue
        elif element.tag == W+'p' and current in values and isinstance(values[current], list):
            values[current].append(_text(element))
        else:
            raise ValidationError('Ada tabel/isi di luar bagian template. Pertahankan bagian dan penanda Word PRISMA.')
    if found != expected:
        raise ValidationError('Bagian atau urutan template Word berubah. Pertahankan judul bagian dan tabel; unduh ulang Word bila penandanya terhapus.')
    return {r: '\n'.join(v) if isinstance(v, list) else v for r, v in values.items()}


def _legacy(elements, item, notes_always=False):
    """Accept downloads made before this patch when their body layout is intact."""
    values = {}; pos = 0
    for role, kind, value in roles(item):
        if role.endswith('_note') and not value and not notes_always:
            values[role] = ''; continue
        if pos >= len(elements) or elements[pos].tag != W+kind:
            raise ValidationError('Struktur Word lama berubah. Unduh Word terbaru agar penanda bagian tersedia, lalu pindahkan hasil edit ke template tersebut.')
        el = elements[pos]; pos += 1
        values[role] = _text(el) if kind == 'p' else el
    if pos != len(elements):
        raise ValidationError('Jumlah paragraf/bagian Word lama berubah. Gunakan Unduh Word terbaru untuk mengimpor paragraf tambahan.')
    return values


def import_word(raw, data, number):
    if kind(data, number) != 'content': raise ValidationError('Unggah Word tersedia untuk lampiran teks/tabel. Bagan diedit melalui Draw.io.')
    item = get_item(data, number); elements, identifier = _read_package(raw)
    tagged = identifier.startswith(IDENTIFIER+'|')
    if tagged:
        valid={f'{IDENTIFIER}|{number}|{view_hash(data, number)}'}
        if display_number(data, number)==number:valid.add(f'{IDENTIFIER}|{number}|{item_hash(item)}')
        if identifier not in valid:
            raise ValidationError('Word berasal dari lampiran lain atau isi PRISMA telah berubah sejak Word diunduh. Unduh Word terbaru dan pindahkan hasil edit ke sana.')
        present = [n.get(W+'name')[len(PREFIX):] for el in elements for n in el.iter(W+'bookmarkStart') if n.get(W+'name','').startswith(PREFIX)]
        expected = [role for role, _, _ in roles(item)]
        if present == expected:
            values = _bookmarked(elements, item)
        elif len(set(present)) == len(present) and present == [r for r in expected if r in present]:
            # Some Word edits replace a whole paragraph/cell and drop its bookmark.
            # An exact body layout still provides an unambiguous positional mapping.
            try: values = _legacy(elements, item, notes_always=True)
            except ValidationError as exc:
                raise ValidationError('Bagian atau urutan template Word berubah. Gunakan Word terbaru dengan susunan bagian/tabel tetap, atau edit melalui formulir PRISMA.') from exc
        else:
            raise ValidationError('Bagian atau urutan template Word berubah; unduh ulang Word PRISMA.')
    else:
        if any(n.get(W+'name','').startswith(PREFIX) for el in elements for n in el.iter(W+'bookmarkStart')):
            raise ValidationError('Identitas template Word tidak lengkap. Gunakan Unduh Word terbaru.')
        values = _legacy(elements, item)
    result = copy.deepcopy(data); target = get_item(result, number); shown = display_number(data, number)
    for s, section in enumerate(target['sections']):
        suffix = '.'+chr(65+s) if len(item['sections']) > 1 else ''
        prefix = rf'Lampiran\s+{shown}{re.escape(suffix)}\s*[-\u2013\u2014]\s*(.+)'
        heading = re.fullmatch(prefix, values[f's{s}_title'].strip(), flags=re.I | re.S)
        if not heading: raise ValidationError(f'Pertahankan awalan judul "Lampiran {shown}{suffix} -" sesuai nomor lampiran.')
        section['title'] = heading[1].strip()
        if len(item['sections']) == 1: target['title'] = section['title']
        section['note'] = values[f's{s}_note']
        for b, block in enumerate(section['blocks']):
            value = values[f's{s}_b{b}']
            if block['type'] == 'text': block['text'] = value
            else: section['blocks'][b] = _table(value, block)
    validate_data(result)
    if len(json.dumps(target).encode()) > 350_000:
        raise ValidationError('Isi lampiran terlalu panjang untuk impor; ringkas teksnya.')
    return result, not tagged


def differences(before, after):
    result = []
    def add(label, a, b):
        if a != b: result.append({'label': label, 'before': a, 'after': b})
    add('Judul lampiran', before['title'], after['title'])
    for s, (old, new) in enumerate(zip(before['sections'], after['sections'])):
        base = f'Bagian {chr(65+s)}: '
        if len(before['sections']) > 1: add(base+'judul', old['title'], new['title'])
        add(base+'keterangan', old['note'], new['note'])
        for b, (a, z) in enumerate(zip(old['blocks'], new['blocks'])):
            label = base+f'blok {b+1}'
            if a['type'] == 'text': add(label+' uraian', a['text'], z['text']); continue
            for c, (av, zv) in enumerate(zip(a['columns'], z['columns'])): add(label+f' judul kolom {c+1}', av, zv)
            add(label+' jumlah baris', str(len(a['rows'])), str(len(z['rows'])))
            for r in range(max(len(a['rows']), len(z['rows']))):
                av = a['rows'][r] if r < len(a['rows']) else ['']*len(a['columns'])
                zv = z['rows'][r] if r < len(z['rows']) else ['']*len(z['columns'])
                for c, (aa, zz) in enumerate(zip(av, zv)): add(label+f' baris {r+1}, kolom {c+1}', aa, zz)
    return result
