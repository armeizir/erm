"""Edit the eight source captions of the known MRK-02 annex, without moving its contents."""
from dataclasses import dataclass
from hashlib import sha256
from html import escape
from io import BytesIO
import json
import re
from django.core.exceptions import ValidationError
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ContentStream
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

ANNEX_NAME = 'Lampiran Evaluasi Kinerja MR - Rev.06 (PDF Terintegrasi)'
SOURCE_SHA256 = 'a425e86e3ce05782aab73925da680601adf64fd349f02c2dcc768bfa1831f85b'
META_KEY = '/PRISMAAnnexNotesV1'
SOURCE_NAME = 'prisma_annex_source_v1.pdf'
MAX_BYTES = 2_000_000
TITLES = (
    'Bagan Alir Pemantauan Profil Risiko', 'Penilaian Efektivitas Kontrol',
    'Rencana Pemantauan Risiko', 'Kertas Kerja Pemantauan KRI',
    'Peta Dinamika Risiko', 'Format Laporan Risiko Korporat',
    'Format Laporan Risiko Unit/Bidang', 'Formulir Pencatatan Kejadian Risiko',
)
DEFAULT_NOTES = tuple(
    f'Diadaptasi dari halaman {page} PDF sumber Rev. 05; disajikan kembali untuk melengkapi draf Rev. 06.'
    for page in (7, 8, 9, 9, 9, 10, 11, 12)
)

def digest(data):
    return sha256(data).hexdigest()

def is_target(document):
    return (str(document.jenis), str(document.nomor).lower(), str(document.revisi)) == (
        'PI', 'pi-bright-corp-mrk-02', '06')

def read_file(field):
    with field.open('rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValidationError('PDF lampiran melebihi batas editor 2 MB.')
    return raw

def _reader(raw):
    if len(raw) > MAX_BYTES:
        raise ValidationError('PDF lampiran melebihi batas editor 2 MB.')
    try:
        reader = PdfReader(BytesIO(raw))
        if reader.is_encrypted or len(reader.pages) != 8:
            raise ValueError('Jumlah halaman atau enkripsi tidak sesuai.')
        return reader
    except Exception as exc:
        raise ValidationError('PDF lampiran tidak dapat dibaca oleh editor keterangan.') from exc

def _fingerprint(pages):
    records = []
    for page in pages:
        contents = page.get_contents()
        resources = page.get('/Resources', {})
        resources = resources.get_object() if hasattr(resources, 'get_object') else resources
        objects = resources.get('/XObject', {})
        objects = objects.get_object() if hasattr(objects, 'get_object') else objects
        streams = []
        for name, ref in sorted(objects.items()):
            obj = ref.get_object()
            streams.append([str(name), digest(obj.get_data())])
        records.append({'box': [str(v) for v in page.mediabox],
                        'rotation': int(page.get('/Rotate', 0)),
                        'contents': digest(contents.get_data() if contents is not None else b''),
                        'objects': streams})
    return digest(json.dumps(records, sort_keys=True).encode())

@dataclass(frozen=True)
class NotesState:
    source: bytes
    notes: tuple
    history_id: str = ''

def read_state(raw):
    if digest(raw) == SOURCE_SHA256:
        _reader(raw)
        return NotesState(raw, DEFAULT_NOTES)
    reader = _reader(raw)
    try:
        info = json.loads(str((reader.metadata or {}).get(META_KEY, '')))
        if not isinstance(info, dict) or info.get('version') != 1 or info.get('source_sha256') != SOURCE_SHA256:
            raise ValueError('Profil tidak dikenali.')
        values = info.get('notes')
        if not isinstance(values, list) or len(values) != 8 or any(not isinstance(v, str) or len(v) > 240 for v in values):
            raise ValueError('Keterangan tidak valid.')
        if info.get('fingerprint') != _fingerprint(reader.pages):
            raise ValueError('PDF telah diubah di luar editor.')
        sources = reader.attachments.get(SOURCE_NAME, [])
        if len(sources) != 1 or len(sources[0]) > MAX_BYTES or digest(sources[0]) != SOURCE_SHA256:
            raise ValueError('Sumber editor berubah.')
        history = info.get('history_id', '')
        if history and not re.fullmatch(r'[a-f0-9]{32}', history):
            raise ValueError('Identitas backup tidak valid.')
        return NotesState(sources[0], tuple(values), history)
    except Exception as exc:
        raise ValidationError('PDF ini berbeda dari lampiran paket Rev.06 yang didukung. Tidak ada berkas diubah; perlu penyesuaian terhadap PDF terbaru.') from exc

def normalise_notes(values):
    if len(values) != 8:
        raise ValidationError('Editor memerlukan delapan keterangan halaman.')
    result = []
    for i, value in enumerate(values, 1):
        if not isinstance(value, str):
            raise ValidationError(f'Keterangan halaman {i} tidak valid.')
        text = ' '.join(value.split())
        if len(text) > 240:
            raise ValidationError(f'Keterangan halaman {i} melebihi 240 karakter.')
        try:
            text.encode('cp1252')
        except UnicodeEncodeError as exc:
            raise ValidationError(f'Karakter pada keterangan halaman {i} belum didukung. Gunakan huruf Latin dan tanda baca umum.') from exc
        result.append(text)
    return tuple(result)

def _paragraph(text, width, page_number):
    if not text:
        return None
    for size in (10, 9.5, 9, 8.5, 8):
        style = ParagraphStyle('AnnexNote', fontName='Helvetica', fontSize=size,
                               leading=14, textColor='#000000')
        paragraph = Paragraph(escape(text), style)
        if paragraph.wrap(width, 14)[1] <= 14:
            return paragraph
    raise ValidationError(f'Keterangan halaman {page_number} terlalu panjang untuk ruang semula. Ringkas kalimat agar tabel dan bagan tetap pada posisinya.')

def render_notes(raw, values, history_id=''):
    state = read_state(raw)
    notes = normalise_notes(values)
    if history_id and not re.fullmatch(r'[a-f0-9]{32}', history_id):
        raise ValidationError('Identitas backup tidak valid.')
    base = _reader(state.source)
    writer = PdfWriter()
    for index, source_page in enumerate(base.pages):
        page = writer.add_page(source_page)
        stream = ContentStream(page.get_contents(), writer)
        matches = []
        begin, texts = None, []
        for pos, (args, op) in enumerate(stream.operations):
            if op == b'BT':
                begin, texts = pos, []
            elif op == b'Tj':
                texts.append(str(args[0]))
            elif op == b'ET' and begin is not None:
                if ' '.join(' '.join(texts).split()) == DEFAULT_NOTES[index]:
                    matches.append((begin, pos))
                begin = None
        if len(matches) != 1:
            raise ValidationError(f'Posisi keterangan halaman {index+1} berbeda; PDF tidak diubah.')
        first, last = matches[0]
        stream.operations = stream.operations[:first] + stream.operations[last+1:]
        page.replace_contents(stream)
        width, height = float(page.mediabox.width), float(page.mediabox.height)
        paragraph = _paragraph(notes[index], width-80, index+1)
        if paragraph:
            overlay = BytesIO()
            canvas = Canvas(overlay, pagesize=(width, height), invariant=1)
            paragraph.drawOn(canvas, 40, height-111)
            canvas.save()
            page.merge_page(PdfReader(BytesIO(overlay.getvalue())).pages[0])
    metadata = {str(k): str(v) for k, v in (base.metadata or {}).items() if v is not None}
    metadata[META_KEY] = json.dumps({'version': 1, 'source_sha256': SOURCE_SHA256,
                                    'notes': list(notes), 'fingerprint': _fingerprint(writer.pages),
                                    'history_id': history_id}, ensure_ascii=False)
    writer.add_metadata(metadata)
    writer.add_attachment(SOURCE_NAME, state.source)
    output = BytesIO()
    writer.write(output)
    result = output.getvalue()
    # Verify the same metadata, source and page contents can be reopened before storage.
    checked = read_state(result)
    if checked.notes != notes:
        raise ValidationError('Verifikasi hasil PDF gagal; berkas tidak disimpan.')
    return result
