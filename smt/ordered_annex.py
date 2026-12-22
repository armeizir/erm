"""Dynamic annex order with stable content keys and a backward-compatible reader."""
import base64,copy,json,re
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from html import escape
from django.core.exceptions import ValidationError
from pypdf import PdfReader,PdfWriter,Transformation
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4,landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import BaseDocTemplate,Frame,PageTemplate,NextPageTemplate,PageBreak,Paragraph,Spacer,Table,TableStyle,Image
from . import ordered_annex_v2 as v2
from .ordered_annex_legacy import _fingerprint

ANNEX_NAME=v2.ANNEX_NAME
FINAL_TITLE=v2.FINAL_TITLE
META='/PRISMAOrderedAnnexV3'
MAX_BYTES=v2.MAX_BYTES
MAX_ITEMS=50
MAX_RECORDS=100
MAX_PDF=5_000_000
is_target=v2.is_target
read_file=v2.read_file
png_bytes=v2.png_bytes
_p=v2._p
_text=v2._text


def upgrade(data):
    result=copy.deepcopy(data)
    if result.get('version')==2:
        result.update(version=3,catalog=list(range(1,8)),extra_items=[],native_title=FINAL_TITLE,native_note='')
    return result


def initial_data():return upgrade(v2.initial_data())
def order(data):return data['catalog']

def get_item(data,key):
    if type(key) is not int:raise ValidationError('Identitas lampiran tidak valid.')
    if 1<=key<=6:return data['items'][key-1]
    if key==7:return {'number':7,'title':data['native_title'],'sections':[{'title':data['native_title'],'note':data['native_note'],'orientation':'portrait','blocks':[]}],'kind':'native'}
    for item in data['extra_items']:
        if item['number']==key:return item
    raise ValidationError('Lampiran tidak ditemukan.')


def kind(data,key):
    if key==7:return 'native'
    if key==1:return 'diagram'
    return get_item(data,key).get('kind','content')


def display_number(data,key):
    try:return order(data).index(key)+1
    except ValueError as exc:raise ValidationError('Lampiran telah dihapus dari urutan. Muat ulang halaman.') from exc


def entries(data):
    return [{'key':key,'number':i,'title':get_item(data,key)['title'],'kind':kind(data,key)} for i,key in enumerate(order(data),1)]


def _validate_section(section):
    _text(section['title'],160);_text(section['note'],1000)
    if not section['title'].strip() or section['orientation'] not in {'portrait','landscape'} or not isinstance(section['blocks'],list) or len(section['blocks'])>12:raise ValueError('section')
    for block in section['blocks']:
        if block['type']=='text':_text(block['text'],4000)
        elif block['type']=='table':
            cols=block['columns'];rows=block['rows'];widths=block['widths']
            if not 1<=len(cols)<=12 or len(rows)>100 or len(widths)!=len(cols) or any(type(w) not in {int,float} or not 0<w<=1000 for w in widths):raise ValueError('table')
            for x in cols:_text(x,240)
            for row in rows:
                if len(row)!=len(cols):raise ValueError('columns')
                for x in row:_text(x,1500)
            if 'colors' in block:
                if len(rows)!=len(block['colors']) or any(len(row)!=len(cols)-1 for row in block['colors']):raise ValueError('matrix')
                for row in block['colors']:
                    for x in row:
                        if not re.fullmatch('#[a-fA-F0-9]{6}',x):raise ValueError('color')
        else:raise ValueError('block')


def _validate_diagram(diagram):
    from .diagram_service import validate_xml,parse_xml
    validate_xml(diagram['xml']);png_bytes(diagram)
    root=parse_xml(diagram['xml'])
    if root.tag=='mxfile' and len(root)!=1:raise ValueError('single page')
    if diagram['orientation'] not in {'auto','portrait','landscape'} or type(diagram['version']) is not int or not 1<=diagram['version']<1000000:raise ValueError('diagram version')


def clean_pdf(raw):
    """Import static pages only: annotation/actions and document-level attachments are not copied."""
    if not raw or len(raw)>MAX_PDF:raise ValidationError('PDF maksimal 5 MB.')
    try:
        reader=PdfReader(BytesIO(raw))
        if reader.is_encrypted or not 1<=len(reader.pages)<=30:raise ValueError('pages')
        writer=PdfWriter()
        for source in reader.pages:
            if not 0<float(source.mediabox.width)<=5000 or not 0<float(source.mediabox.height)<=5000:raise ValueError('size')
            page=writer.add_page(source)
            for name in ('/Annots','/AA','/A','/OpenAction'):page.pop(name,None)
        out=BytesIO();writer.write(out)
        if len(out.getvalue())>MAX_PDF:raise ValueError('size')
        return out.getvalue()
    except Exception as exc:raise ValidationError('PDF tidak dapat dibaca, terenkripsi, terlalu besar, atau melebihi 30 halaman.') from exc


def pdf_bytes(item):
    try:
        value=base64.b64decode(item['pdf'],validate=True)
        if len(value)>MAX_PDF or sha256(value).hexdigest()!=item['pdf_sha']:raise ValueError('hash')
        reader=PdfReader(BytesIO(value))
        if reader.is_encrypted or not 1<=len(reader.pages)<=30:raise ValueError('pages')
        return value
    except Exception as exc:raise ValidationError('Sumber PDF lampiran tidak valid.') from exc


def validate_data(data):
    try:
        if not isinstance(data,dict) or data.get('version')!=3:raise ValueError('version')
        v2.validate_data({**data,'version':2})
        _text(data['native_title'],160);_text(data['native_note'],1000)
        if not data['native_title'].strip() or not isinstance(data['extra_items'],list) or len(data['extra_items'])>MAX_RECORDS-7:raise ValueError('records')
        keys=list(range(1,8))
        for item in data['extra_items']:
            key=item['number']
            if type(key) is not int or not 8<=key<1000000 or key in keys:raise ValueError('key')
            keys.append(key);_text(item['title'],160)
            if not item['title'].strip() or not 1<=len(item['sections'])<=8 or item.get('kind') not in {'content','diagram','pdf'}:raise ValueError('item')
            for section in item['sections']:_validate_section(section)
            if item['kind']=='diagram':
                if len(item['sections'])!=1:raise ValueError('diagram sections')
                _validate_diagram(item['diagram'])
            if item['kind']=='pdf':
                if len(item['sections'])!=1 or item['sections'][0]['blocks']:raise ValueError('PDF layout')
                pdf_bytes(item)
        layout=order(data)
        if not isinstance(layout,list) or len(layout)>MAX_ITEMS or len(layout)!=len(set(layout)) or any(type(k) is not int or k not in keys for k in layout):raise ValueError('order')
        if len(json.dumps(data).encode())>14_000_000:raise ValueError('size')
    except ValidationError:raise
    except Exception as exc:raise ValidationError('Struktur atau urutan lampiran tidak valid; perubahan tidak disimpan.') from exc
    return data


@dataclass
class State:
    data:dict
    history_id:str=''


def load_data(raw):
    if len(raw)>MAX_BYTES:raise ValidationError('Lampiran melebihi 20 MB.')
    try:
        reader=PdfReader(BytesIO(raw));encoded=(reader.metadata or {}).get(META)
        if not encoded:
            old=v2.load_data(raw);return State(validate_data(upgrade(old.data)),old.history_id)
        if reader.is_encrypted or not 1<=len(reader.pages)<=80:raise ValueError('pages')
        info=json.loads(str(encoded));history=info.get('history_id','')
        if info.get('fingerprint')!=_fingerprint(reader.pages) or history and not re.fullmatch('[a-f0-9]{32}',history):raise ValueError('fingerprint/history')
        return State(validate_data(info['data']),history)
    except ValidationError:raise
    except Exception as exc:raise ValidationError('PDF lampiran tidak dikenali atau berubah di luar aplikasi; tidak ada data ditimpa.') from exc


def native_item(document,data):
    row=document.process_diagrams.first() if document is not None else None
    if not row or not row.include_pdf or not row.xml or not row.preview_png:raise ValidationError('Bagan Direksi belum lengkap/sertakan PDF tidak aktif. Simpan Draw.io beserta preview, atau hapus bagan dari urutan lampiran.')
    item=copy.deepcopy(get_item(data,7));item['diagram']={'xml':row.xml,'png':base64.b64encode(bytes(row.preview_png)).decode(),'orientation':row.orientation,'version':row.version}
    # Existing native records keep their established XML format; rendering uses the stored PNG.
    png_bytes(item['diagram']);return item


def _render_structured(item,n,document):
    output=BytesIO();pdf=BaseDocTemplate(output,pagesize=A4);story=[]
    for k,section in enumerate(item['sections']):
        orient=section['orientation']
        if 'diagram' in item:
            orient=item['diagram']['orientation']
            if orient=='auto':
                from PIL import Image as PILImage
                with PILImage.open(BytesIO(png_bytes(item['diagram']))) as im:orient='landscape' if im.width>im.height else 'portrait'
        size=landscape(A4) if orient=='landscape' else A4;w,h=size;usable=w-80;template=f'annex_{n}_{k}'
        def header(canvas,doc,no=n):
            pw,ph=canvas._pagesize;canvas.setFont('Helvetica-Bold',9);canvas.setFillColor(colors.HexColor('#16475B'))
            canvas.drawString(40,ph-30,f'{document.nomor} | Rev. {document.revisi}' if document else 'PI-bright-CORP-MRK-02 | Rev. 06');canvas.drawRightString(pw-40,ph-30,'PT PLN BATAM');canvas.line(40,ph-40,pw-40,ph-40)
            canvas.setFont('Helvetica',8);canvas.drawString(40,24,document.get_status_display() if document else 'Draft');canvas.drawRightString(pw-40,24,f'Lampiran {no} | Halaman {doc.page}')
        pdf.addPageTemplates(PageTemplate(id=template,pagesize=size,frames=[Frame(40,45,usable,h-110,leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)],onPage=header))
        if story:story.extend([NextPageTemplate(template),PageBreak()])
        suffix='.'+chr(65+k) if len(item['sections'])>1 else '';title=section['title'] if suffix else item['title']
        heading=_p(f'Lampiran {n}{suffix} - {title}',14);heading.keepWithNext=True;story.append(heading)
        note=_p(section['note']) if section['note'] else None
        if note:story.append(note)
        if 'diagram' in item:
            from .diagram_preview_sync import checked_png
            image=Image(BytesIO(checked_png(png_bytes(item['diagram']),item['diagram']['xml'])));_,hh=heading.wrap(usable,h);nh=note.wrap(usable,h)[1] if note else 0;available=h-140-hh-nh
            if available<120:raise ValidationError('Keterangan bagan terlalu panjang untuk halaman PDF.')
            scale=min(usable/image.imageWidth,available/image.imageHeight);image.drawWidth=image.imageWidth*scale;image.drawHeight=image.imageHeight*scale;image.hAlign='CENTER';story.append(image)
        for block in section['blocks']:
            if block['type']=='text':
                if block['text']:story.append(_p(block['text']))
            else:
                cols=block['columns'];rows=block['rows'];widths=block['widths'];table=Table([[_p(v,7.5,True) for v in cols]]+[[_p(v,7.5) for v in row] for row in rows],colWidths=[v*usable/sum(widths) for v in widths],repeatRows=1,rowHeights=[None]+[24 if not any(v.strip() for v in row) else None for row in rows]);table.splitInRow=1
                table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#16475B')),('GRID',(0,0),(-1,-1),.5,colors.HexColor('#99AFB8')),('VALIGN',(0,0),(-1,-1),'TOP'),('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6)]))
                for y,row in enumerate(block.get('colors',[]),1):
                    for x,color in enumerate(row,1):
                        if y<=len(rows) and x<len(cols):table.setStyle(TableStyle([('BACKGROUND',(x,y),(x,y),colors.HexColor(color))]))
                story.extend([table,Spacer(1,10)])
    from reportlab.platypus.doctemplate import LayoutError
    try:pdf.build(story)
    except LayoutError as exc:raise ValidationError('Isi lampiran tidak muat di PDF. Ringkas teks atau isi sel yang terlalu panjang.') from exc
    return output.getvalue()


def _render_pdf_file(item,n,document):
    from reportlab.pdfgen import canvas
    writer=PdfWriter();reader=PdfReader(BytesIO(pdf_bytes(item)))
    for i,source in enumerate(reader.pages,1):
        source.transfer_rotation_to_content();box=source.mediabox;wide=float(box.width)>float(box.height);w,h=landscape(A4) if wide else A4
        out=BytesIO();c=canvas.Canvas(out,pagesize=(w,h));c.setFont('Helvetica-Bold',9);c.setFillColor(colors.HexColor('#16475B'));c.drawString(40,h-30,f'{document.nomor} | Rev. {document.revisi}' if document else 'PI MRK-02 | Rev. 06');c.drawRightString(w-40,h-30,'PT PLN BATAM');c.line(40,h-40,w-40,h-40)
        title=_p(f'Lampiran {n} - {item["title"]}',14);_,th=title.wrap(w-80,h);title.drawOn(c,40,h-50-th);top=h-65-th
        if item['sections'][0]['note']:
            note=_p(item['sections'][0]['note']);_,nh=note.wrap(w-80,h);note.drawOn(c,40,top-nh);top-=nh+12
        available=top-45
        if available<120:raise ValidationError('Judul/keterangan PDF terlalu panjang.')
        c.setFont('Helvetica',8);c.drawString(40,24,document.get_status_display() if document else 'Draft');c.drawRightString(w-40,24,f'Lampiran {n} | Halaman {i}');c.save()
        page=PdfReader(BytesIO(out.getvalue())).pages[0];scale=min((w-80)/float(box.width),available/float(box.height));x=(w-float(box.width)*scale)/2;y=45+(available-float(box.height)*scale)/2
        transform=Transformation().translate(-float(box.left),-float(box.bottom)).scale(scale).translate(x,y);page.merge_transformed_page(source,transform,over=True);writer.add_page(page)
    out=BytesIO();writer.write(out);return out.getvalue()


def render_pdf(data,document=None,number=None,history_id=''):
    validate_data(data);keys=order(data) if number is None else [number]
    if number is not None:display_number(data,number)
    writer=PdfWriter()
    for key in keys:
        item=native_item(document,data) if key==7 else get_item(data,key);n=display_number(data,key)
        raw=_render_pdf_file(item,n,document) if kind(data,key)=='pdf' else _render_structured(item,n,document)
        reader=PdfReader(BytesIO(raw))
        for page in reader.pages:writer.add_page(page)
        if len(writer.pages)>80:raise ValidationError('Isi lampiran melebihi 80 halaman.')
    if not keys:
        from reportlab.pdfgen import canvas
        out=BytesIO();c=canvas.Canvas(out,pagesize=A4);c.drawString(40,780,'Belum ada lampiran aktif.');c.save();writer.add_page(PdfReader(BytesIO(out.getvalue())).pages[0])
    metadata={'/Title':f'Lampiran {display_number(data,number)}' if number is not None else 'Lampiran PI MRK-02 Rev.06'}
    if number is None:metadata[META]=json.dumps({'data':data,'fingerprint':_fingerprint(writer.pages),'history_id':history_id},ensure_ascii=False)
    writer.add_metadata(metadata);out=BytesIO();writer.write(out)
    if len(out.getvalue())>MAX_BYTES:raise ValidationError('PDF lampiran melebihi 20 MB.')
    return out.getvalue()


def export_docx(data,number):
    from docx import Document
    from docx.shared import Cm,RGBColor
    from docx.enum.section import WD_SECTION,WD_ORIENT
    validate_data(data);item=get_item(data,number);n=display_number(data,number)
    if kind(data,number) in {'native','pdf'}:raise ValidationError('Jenis lampiran ini diunduh sebagai PDF/Draw.io.')
    doc=Document()
    for k,section in enumerate(item['sections']):
        sec=doc.sections[0] if k==0 else doc.add_section(WD_SECTION.NEW_PAGE);orientation=section['orientation']
        if 'diagram' in item:
            orientation=item['diagram']['orientation']
            if orientation=='auto':
                from PIL import Image as PILImage
                with PILImage.open(BytesIO(png_bytes(item['diagram']))) as im:orientation='landscape' if im.width>im.height else 'portrait'
        sec.orientation=WD_ORIENT.LANDSCAPE if orientation=='landscape' else WD_ORIENT.PORTRAIT;sec.page_width=Cm(29.7 if orientation=='landscape' else 21);sec.page_height=Cm(21 if orientation=='landscape' else 29.7);sec.left_margin=sec.right_margin=Cm(1.4);sec.top_margin=sec.bottom_margin=Cm(1.5)
        suffix='.'+chr(65+k) if len(item['sections'])>1 else '';doc.add_heading(f'Lampiran {n}{suffix} - '+(section['title'] if suffix else item['title']),1)
        if section['note']:doc.add_paragraph(section['note'])
        if 'diagram' in item:
            from PIL import Image as PILImage
            with PILImage.open(BytesIO(png_bytes(item['diagram']))) as im:width=min(25 if orientation=='landscape' else 17,(14 if orientation=='landscape' else 22)*im.width/im.height)
            from .diagram_preview_sync import checked_png
            doc.add_picture(BytesIO(checked_png(png_bytes(item['diagram']),item['diagram']['xml'])),width=Cm(width))
        for block in section['blocks']:
            if block['type']=='text':doc.add_paragraph(block['text'])
            else:
                from docx.oxml import OxmlElement
                from docx.oxml.ns import qn
                table=doc.add_table(rows=0,cols=len(block['columns']));table.style='Table Grid'
                for r,row in enumerate([block['columns']]+block['rows']):
                    for c,(cell,value) in enumerate(zip(table.add_row().cells,row)):
                        cell.text=value;color='16475B' if r==0 else (block['colors'][r-1][c-1].lstrip('#') if 'colors' in block and r<=len(block['colors']) and c>0 and c<=len(block['colors'][r-1]) else '')
                        if color:
                            shade=OxmlElement('w:shd');shade.set(qn('w:fill'),color);cell._tc.get_or_add_tcPr().append(shade)
                        if r==0:
                            for run in cell.paragraphs[0].runs:run.font.color.rgb=RGBColor(255,255,255);run.bold=True
    out=BytesIO();doc.save(out);return out.getvalue()


def export_xlsx(data,number):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment,PatternFill,Font
    validate_data(data);item=get_item(data,number);n=display_number(data,number)
    if kind(data,number)!='content':raise ValidationError('Excel tersedia untuk lampiran teks/tabel.')
    wb=Workbook();wb.remove(wb.active);count=0
    for k,section in enumerate(item['sections']):
        for block in section['blocks']:
            if block['type']!='table':continue
            count+=1;sh=wb.create_sheet(f'Lampiran{n}_{k+1}_{count}');sh.append([section['title'] if len(item['sections'])>1 else item['title']]);sh.append([section['note']]);sh.append(block['columns'])
            for row in block['rows']:sh.append(row)
            for r,row in enumerate(block.get('colors',[]),4):
                for c,color in enumerate(row,2):
                    if r<=3+len(block['rows']) and c<=len(block['columns']):sh.cell(r,c).fill=PatternFill('solid',fgColor=color.lstrip('#'))
            for cell in sh[3]:cell.fill=PatternFill('solid',fgColor='16475B');cell.font=Font(color='FFFFFF',bold=True)
            for row in sh:
                for cell in row:
                    cell.alignment=Alignment(wrap_text=True,vertical='top')
                    if isinstance(cell.value,str) and cell.value.startswith(('=','+','-','@')):cell.data_type='s'
            for col in sh.columns:sh.column_dimensions[col[0].column_letter].width=25
            sh.freeze_panes='C4';sh.page_setup.orientation=section['orientation']
    if not count:sh=wb.create_sheet('Keterangan');sh.append([item['title']]);sh.append([item['sections'][0]['note']]);sh.append([block['text'] for block in item['sections'][0]['blocks'] if block['type']=='text'])
    for sh in wb:
        for row in sh:
            for cell in row:
                if isinstance(cell.value,str) and cell.value.startswith(('=','+','-','@')):cell.data_type='s'
    out=BytesIO();wb.save(out);return out.getvalue()
