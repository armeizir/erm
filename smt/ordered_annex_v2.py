"""One numbered, editable source for the six evaluation annexes; Direksi stays native Draw.io."""
import base64,copy,json,re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from html import escape
from django.core.exceptions import ValidationError
from pypdf import PdfReader,PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4,landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import BaseDocTemplate,Frame,PageTemplate,NextPageTemplate,PageBreak,Paragraph,Spacer,Table,TableStyle,Image
from .ordered_annex_legacy import read_state as read_legacy, _fingerprint

ANNEX_NAME='Lampiran Evaluasi Kinerja MR - Rev.06 (PDF Terintegrasi)'
FINAL_TITLE='Alur Proses Pengambilan Keputusan Direksi dengan Konsep 4 Eyes Principle'
META='/PRISMAOrderedAnnexV2'
MAX_BYTES=20_000_000
ASSETS=Path(__file__).resolve().parent/'ordered_assets'

def is_target(doc):
    return (str(doc.jenis),str(doc.nomor).lower(),str(doc.revisi))==('PI','pi-bright-corp-mrk-02','06')

def read_file(field):
    with field.open('rb') as f:raw=f.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:raise ValidationError('Lampiran melebihi batas 20 MB.')
    return raw

def initial_data():
    data=json.loads((ASSETS/'defaults.json').read_text())
    data['items'][0]['diagram']={'xml':(ASSETS/'monitoring.drawio').read_text(),'png':base64.b64encode((ASSETS/'monitoring.png').read_bytes()).decode(),'orientation':'portrait','version':1}
    return data

def _text(value,limit):
    if not isinstance(value,str) or len(value)>limit:raise ValidationError('Teks tidak valid atau terlalu panjang.')
    try:value.encode('cp1252')
    except UnicodeEncodeError as exc:raise ValidationError('Gunakan huruf Latin dan tanda baca umum untuk isi lampiran.') from exc

def png_bytes(diagram):
    try:
        value=base64.b64decode(diagram['png'],validate=True)
        if len(value)>8_000_000:raise ValueError('size')
        from PIL import Image as PILImage
        with PILImage.open(BytesIO(value)) as im:
            if im.format!='PNG' or im.width*im.height>24_000_000 or max(im.size)>12000 or getattr(im,'n_frames',1)!=1:raise ValueError('image')
            im.load()
        return value
    except Exception as exc:raise ValidationError('Preview bagan Lampiran 1 tidak valid.') from exc

def validate_data(data):
    from .diagram_service import validate_xml
    try:
        if not isinstance(data,dict) or data.get('version')!=2 or [x['number'] for x in data['items']]!=list(range(1,7)):raise ValueError('numbering')
        for idx,item in enumerate(data['items']):
            _text(item['title'],160)
            if not item['title'].strip() or len(item['sections'])!=(3 if idx==2 else 1):raise ValueError('sections')
            for section in item['sections']:
                _text(section['title'],160);_text(section['note'],1000)
                if section['orientation'] not in {'portrait','landscape'} or len(section['blocks'])>12:raise ValueError('layout')
                for block in section['blocks']:
                    if block['type']=='text':_text(block['text'],4000)
                    elif block['type']=='table':
                        cols=block['columns'];rows=block['rows']
                        if not 1<=len(cols)<=12 or len(rows)>100 or len(block['widths'])!=len(cols) or any(type(w) not in {int,float} or not 0<w<=1000 for w in block['widths']):raise ValueError('table')
                        for value in cols:_text(value,240)
                        for row in rows:
                            if len(row)!=len(cols):raise ValueError('columns')
                            for cell in row:_text(cell,1500)
                        if 'colors' in block and (len(block['rows'])!=len(block['colors']) or any(len(r)!=len(cols)-1 for r in block['colors'])):raise ValueError('matrix shape')
                        for row in block.get('colors',[]):
                            for color in row:
                                if not re.fullmatch('#[a-fA-F0-9]{6}',color):raise ValueError('color')
                    else:raise ValueError('block')
        diagram=data['items'][0]['diagram']
        validate_xml(diagram['xml']);png_bytes(diagram)
        from .diagram_service import parse_xml
        root=parse_xml(diagram['xml'])
        if root.tag=='mxfile' and len(root)!=1:raise ValueError('single-page diagram required')
        if diagram['orientation'] not in {'portrait','landscape','auto'} or type(diagram['version']) is not int or not 1<=diagram['version']<1000000:raise ValueError('diagram')
        if len(json.dumps(data).encode())>14_000_000:raise ValueError('size')
    except ValidationError:raise
    except Exception as exc:raise ValidationError('Struktur isi lampiran tidak valid; perubahan tidak disimpan.') from exc
    return data

@dataclass
class State:
    data:dict
    history_id:str=''

def load_data(raw):
    if len(raw)>MAX_BYTES:raise ValidationError('Lampiran melebihi batas 20 MB.')
    try:
        r=PdfReader(BytesIO(raw))
        if r.is_encrypted or not 1<=len(r.pages)<=80:raise ValueError('PDF')
        encoded=(r.metadata or {}).get(META)
        if encoded:
            info=json.loads(str(encoded))
            if info.get('fingerprint')!=_fingerprint(r.pages):raise ValueError('changed outside editor')
            history=info.get('history_id','')
            if history and not re.fullmatch('[a-f0-9]{32}',history):raise ValueError('backup')
            return State(validate_data(info['data']),history)
        old=read_legacy(raw)
        data=initial_data();notes=iter(old.notes)
        for item in data['items']:
            for section in item['sections']:section['note']=next(notes)
        return State(validate_data(data))
    except ValidationError:raise
    except Exception as exc:raise ValidationError('PDF lampiran tidak dikenali atau telah diubah di luar editor; tidak ada data ditimpa.') from exc


def _p(text,size=9,white=False):
    return Paragraph(escape(str(text)).replace('\n','<br/>'),ParagraphStyle('cell',fontName='Helvetica',fontSize=size,leading=size*1.35,spaceAfter=7,textColor=colors.white if white else colors.black))

def render_pdf(data,document=None,number=None,history_id=''):
    validate_data(data)
    output=BytesIO();pdf=BaseDocTemplate(output,pagesize=A4)
    story=[];items=[x for x in data['items'] if number is None or x['number']==number]
    for item in items:
        n=item['number']
        for k,section in enumerate(item['sections']):
            orient=section['orientation']
            if n==1:
                diagram=item['diagram'];orient=diagram['orientation']
                if orient=='auto':
                    from PIL import Image as PILImage
                    with PILImage.open(BytesIO(png_bytes(diagram))) as im:orient='landscape' if im.width>im.height else 'portrait'
            size=landscape(A4) if orient=='landscape' else A4;w,h=size;usable=w-80
            template=f'annex_{n}_{k}'
            def header(canvas,doc,no=n):
                pw,ph=canvas._pagesize;canvas.setFont('Helvetica-Bold',9);canvas.setFillColor(colors.HexColor('#16475B'))
                label=f'{document.nomor} | Rev. {document.revisi}' if document else 'PI-bright-CORP-MRK-02 | Rev. 06'
                canvas.drawString(40,ph-30,label);canvas.drawRightString(pw-40,ph-30,'PT PLN BATAM');canvas.line(40,ph-40,pw-40,ph-40)
                canvas.setFont('Helvetica',8);canvas.drawString(40,24,document.get_status_display() if document else 'Draft');canvas.drawRightString(pw-40,24,f'Lampiran {no} | Halaman {doc.page}')
            pdf.addPageTemplates(PageTemplate(id=template,pagesize=size,frames=[Frame(40,45,usable,h-110,leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)],onPage=header))
            if story:story.extend([NextPageTemplate(template),PageBreak()])
            suffix='.'+chr(65+k) if n==3 else ''
            title=section['title'] if n==3 else item['title']
            heading=_p(f'Lampiran {n}{suffix} - {title}',14)
            heading.keepWithNext=True;story.append(heading)
            note=_p(section['note']) if section['note'] else None
            if note:story.append(note)
            if n==1:
                image=Image(BytesIO(png_bytes(item['diagram'])))
                _,hh=heading.wrap(usable,h);nh=note.wrap(usable,h)[1] if note else 0
                available=h-140-hh-nh
                if available<120:raise ValidationError('Keterangan Lampiran 1 terlalu panjang untuk halaman bagan. Ringkas keterangannya.')
                scale=min(usable/image.imageWidth,available/image.imageHeight)
                image.drawWidth=image.imageWidth*scale;image.drawHeight=image.imageHeight*scale;image.hAlign='CENTER';story.append(image)
            for block in section['blocks']:
                if block['type']=='text':
                    if block['text']:story.append(_p(block['text']))
                else:
                    columns=block['columns'];rows=block['rows'];widths=block['widths']
                    table=Table([[_p(v,7.5,True) for v in columns]]+[[_p(v,7.5) for v in row] for row in rows],colWidths=[v*usable/sum(widths) for v in widths],repeatRows=1,rowHeights=[None]+[24 if not any(v.strip() for v in row) else None for row in rows])
                    table.splitInRow=1
                    table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#16475B')),('GRID',(0,0),(-1,-1),.5,colors.HexColor('#99AFB8')),('VALIGN',(0,0),(-1,-1),'TOP'),('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6)]))
                    for y,row in enumerate(block.get('colors',[]),1):
                        for x,color in enumerate(row,1):
                            if y<=len(rows) and x<len(columns):table.setStyle(TableStyle([('BACKGROUND',(x,y),(x,y),colors.HexColor(color))]))
                    story.extend([table,Spacer(1,10)])
    from reportlab.platypus.doctemplate import LayoutError
    try:pdf.build(story)
    except LayoutError as exc:raise ValidationError('Isi lampiran tidak muat dalam tata letak PDF. Ringkas isi sel atau uraian yang terlalu panjang.') from exc
    reader=PdfReader(BytesIO(output.getvalue()))
    if len(reader.pages)>80:raise ValidationError('Isi lampiran terlalu panjang; ringkas hingga maksimal 80 halaman.')
    writer=PdfWriter();writer.append_pages_from_reader(reader)
    metadata={'/Title':f'Lampiran {number}' if number else 'Lampiran 1-6 PI MRK-02 Rev.06'}
    if number is None:metadata[META]=json.dumps({'data':data,'fingerprint':_fingerprint(writer.pages),'history_id':history_id},ensure_ascii=False)
    writer.add_metadata(metadata);result=BytesIO();writer.write(result)
    if len(result.getvalue())>MAX_BYTES:raise ValidationError('Hasil PDF melebihi 20 MB.')
    return result.getvalue()


def export_docx(data,number):
    from docx import Document
    from docx.shared import Cm
    from docx.enum.section import WD_SECTION,WD_ORIENT
    item=data['items'][number-1];doc=Document()
    for k,section in enumerate(item['sections']):
        sec=doc.sections[0] if k==0 else doc.add_section(WD_SECTION.NEW_PAGE)
        orientation=section['orientation']
        if number==1:
            orientation=item['diagram']['orientation']
            if orientation=='auto':
                from PIL import Image as PILImage
                with PILImage.open(BytesIO(png_bytes(item['diagram']))) as im:orientation='landscape' if im.width>im.height else 'portrait'
        if orientation=='landscape':sec.orientation=WD_ORIENT.LANDSCAPE;sec.page_width=Cm(29.7);sec.page_height=Cm(21)
        else:sec.orientation=WD_ORIENT.PORTRAIT;sec.page_width=Cm(21);sec.page_height=Cm(29.7)
        sec.left_margin=sec.right_margin=Cm(1.4);sec.top_margin=sec.bottom_margin=Cm(1.5)
        suffix='.'+chr(65+k) if number==3 else ''
        doc.add_heading(f'Lampiran {number}{suffix} - '+(section['title'] if number==3 else item['title']),1)
        if section['note']:doc.add_paragraph(section['note'])
        if number==1:
            from PIL import Image as PILImage
            with PILImage.open(BytesIO(png_bytes(item['diagram']))) as im:picture_width=min(25 if orientation=='landscape' else 17,(14 if orientation=='landscape' else 22)*im.width/im.height)
            doc.add_picture(BytesIO(png_bytes(item['diagram'])),width=Cm(picture_width))
        for block in section['blocks']:
            if block['type']=='text':doc.add_paragraph(block['text'])
            else:
                table=doc.add_table(rows=0,cols=len(block['columns']));table.style='Table Grid'
                from docx.oxml import OxmlElement
                from docx.oxml.ns import qn
                for r,row in enumerate([block['columns']]+block['rows']):
                    cells=table.add_row().cells
                    for c,(cell,text) in enumerate(zip(cells,row)):
                        cell.text=text
                        color='16475B' if r==0 else (block['colors'][r-1][c-1].lstrip('#') if 'colors' in block and r<=len(block['colors']) and c>0 and c<=len(block['colors'][r-1]) else '')
                        if color:
                            shade=OxmlElement('w:shd');shade.set(qn('w:fill'),color);cell._tc.get_or_add_tcPr().append(shade)
                        if r==0:
                            from docx.shared import RGBColor
                            for run in cell.paragraphs[0].runs:run.font.color.rgb=RGBColor(255,255,255);run.bold=True
    out=BytesIO();doc.save(out);return out.getvalue()


def export_xlsx(data,number):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment,PatternFill,Font
    wb=Workbook();wb.remove(wb.active);count=0;item=data['items'][number-1]
    for k,section in enumerate(item['sections']):
        for j,block in enumerate(section['blocks']):
            if block['type']!='table':continue
            count+=1;sheet=wb.create_sheet(f'Lampiran{number}_{k+1}_{count}');sheet.append([section['title'] if number==3 else item['title']]);sheet.append([section['note']]);sheet.append(block['columns'])
            for row in block['rows']:sheet.append(row)
            for r,row in enumerate(block.get('colors',[]),4):
                for c,color in enumerate(row,2):
                    if r<=3+len(block['rows']) and c<=len(block['columns']):sheet.cell(r,c).fill=PatternFill('solid',fgColor=color.lstrip('#'))
            for cell in sheet[3]:cell.fill=PatternFill('solid',fgColor='16475B');cell.font=Font(color='FFFFFF',bold=True)
            for row in sheet:
                for cell in row:cell.alignment=Alignment(wrap_text=True,vertical='top')
            for col in sheet.columns:sheet.column_dimensions[col[0].column_letter].width=25
            sheet.freeze_panes='C4';sheet.page_setup.orientation=section['orientation']
            # Template text beginning '=' remains text, not an executable spreadsheet formula.
            for row in sheet:
                for cell in row:
                    if isinstance(cell.value,str) and cell.value.startswith(('=','+','-','@')):cell.data_type='s'
    if not count:sheet=wb.create_sheet('Keterangan');sheet.append([item['title']]);sheet.append([item['sections'][0]['note']])
    out=BytesIO();wb.save(out);return out.getvalue()
